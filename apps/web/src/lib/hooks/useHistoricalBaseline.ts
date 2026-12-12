'use client';

import { useEffect, useLayoutEffect, useRef, useState } from 'react';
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
 *
 * Review pass 3 (F18) — the reset on an id change happens DURING RENDER
 * (React's setState-in-render pattern) and this render's own return is
 * nulled, so not even the first committed frame for the new id carries the
 * previous deal's baseline as settled.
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
  const currentId = dealId ?? null;
  const [servedId, setServedId] = useState<string | null>(currentId);
  const switching = servedId !== currentId;
  if (switching) {
    setServedId(currentId);
    setBaseline(null);
    setLoading(false);
    setSettled(false);
  }

  // Review pass 5 (F32) — the in-flight request, aborted in the COMMIT phase
  // (a layout-effect cleanup, synchronous, before paint) the moment the id
  // changes. The passive-effect cleanup below aborts it too, but that runs
  // after paint: a response landing between the new id's commit and that
  // flush passed the abort check and wrote the old deal's baseline under the
  // new id.
  const ctrlRef = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    return () => {
      ctrlRef.current?.abort();
      ctrlRef.current = null;
    };
  }, [currentId]);

  useEffect(() => {
    setSettled(false);
    // Review pass 2 (F11): a skip path owns `loading` too — the aborted request
    // of a previous id no longer clears it (see `finally`), so clear it here.
    if (!dealId) {
      setBaseline(null);
      setLoading(false);
      setSettled(true);
      return;
    }
    if (!isWorkerConnected()) {
      setBaseline(null);
      setLoading(false);
      setSettled(true);
      return;
    }
    // Numeric ids are mock projects — skip the worker call.
    if (/^\d+$/.test(dealId)) {
      setBaseline(null);
      setLoading(false);
      setSettled(true);
      return;
    }
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    setLoading(true);
    api.validation
      .historicalBaseline(dealId, ctrl.signal)
      .then((b: HistoricalBaselineResponse) => {
        if (ctrl.signal.aborted) return;
        setBaseline(b);
      })
      .catch((err: unknown) => {
        if (ctrl.signal.aborted || (err as { name?: string })?.name === 'AbortError') return;
        // Non-blocking — the panel hides on null. Log so a real
        // worker fault still surfaces in the console.
        console.warn('useHistoricalBaseline:', err);
        setBaseline(null);
      })
      .finally(() => {
        // An aborted request (id changed / unmounted) settles nothing and
        // clears nothing: the effect run for the new id owns `loading` and
        // `settled` from here (F11 — it used to clear `loading` while the new
        // id's request was still in flight).
        if (ctrl.signal.aborted) return;
        setLoading(false);
        setSettled(true);
      });
    return () => ctrl.abort();
  }, [dealId]);

  if (switching) {
    // F18 — this very render is for the new id: nothing of the old deal leaves the hook.
    return { baseline: null, loading: false, settled: false };
  }
  return { baseline, loading, settled };
}
