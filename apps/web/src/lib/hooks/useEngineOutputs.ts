'use client';

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  api,
  EngineName,
  EngineOutputResponse,
  EngineOutputsResponse,
  isWorkerConnected,
  userMessage,
} from '@/lib/api';

// ────────────────────────────────────────────────────────────────────
// Lightweight pubsub so `useEngineRun` can poke every mounted
// `useEngineOutputs(dealId)` consumer to re-fetch when a run completes.
// Avoids a heavier React context for what's effectively an event bus.
// ────────────────────────────────────────────────────────────────────

type Listener = () => void;
const listeners = new Map<string, Set<Listener>>();

export function subscribeEngineOutputs(dealId: string, fn: Listener): () => void {
  const key = String(dealId);
  let bucket = listeners.get(key);
  if (!bucket) {
    bucket = new Set();
    listeners.set(key, bucket);
  }
  bucket.add(fn);
  return () => {
    bucket?.delete(fn);
    if (bucket && bucket.size === 0) listeners.delete(key);
  };
}

export function notifyEngineOutputsChanged(dealId: string): void {
  const bucket = listeners.get(String(dealId));
  bucket?.forEach((fn) => fn());
}

// ────────────────────────────────────────────────────────────────────
// Run history (in-memory, per-tab) — populated as runs complete.
// Surfaced by the "Last run" footer + run history popover.
// ────────────────────────────────────────────────────────────────────

export interface EngineRunRecord {
  runId: string;
  startedAt: Date;
  completedAt: Date | null;
  engineCount: number;
  status: 'running' | 'complete' | 'failed';
  summary: string;
  costUsd: number;
}

const runHistory = new Map<string, EngineRunRecord[]>();
const historyListeners = new Map<string, Set<Listener>>();

export function recordEngineRun(dealId: string, run: EngineRunRecord): void {
  const key = String(dealId);
  const list = runHistory.get(key) ?? [];
  // Replace existing record if same runId, otherwise prepend.
  const existing = list.findIndex((r) => r.runId === run.runId);
  if (existing >= 0) {
    list[existing] = run;
  } else {
    list.unshift(run);
  }
  runHistory.set(key, list.slice(0, 20));
  historyListeners.get(key)?.forEach((fn) => fn());
}

export function getEngineRunHistory(dealId: string): EngineRunRecord[] {
  return runHistory.get(String(dealId)) ?? [];
}

function subscribeHistory(dealId: string, fn: Listener): () => void {
  const key = String(dealId);
  let bucket = historyListeners.get(key);
  if (!bucket) {
    bucket = new Set();
    historyListeners.set(key, bucket);
  }
  bucket.add(fn);
  return () => {
    bucket?.delete(fn);
    if (bucket && bucket.size === 0) historyListeners.delete(key);
  };
}

// ────────────────────────────────────────────────────────────────────
// Hooks
// ────────────────────────────────────────────────────────────────────

export interface UseEngineOutputsResult {
  outputs: EngineOutputsResponse | null;
  /** Previous outputs snapshot — used to compute "what just changed". */
  previous: EngineOutputsResponse | null;
  loading: boolean;
  /** True once the first fetch has completed (success or failure) — lets
   *  consumers hold a skeleton instead of an empty state during it. */
  settled: boolean;
  /**
   * The last fetch FAILED (worker unreachable, 5xx, timeout) — a different
   * state from "the model has not run", which is `outputs` null with no
   * error. Consumers render an error card with Retry (`refresh`) for the
   * former and the not-run empty state only for the latter. Cleared by the
   * next successful fetch; null when the worker is not configured.
   */
  error: string | null;
  lastRunAt: Date | null;
  refresh: () => Promise<void>;
}

export function useEngineOutputs(dealId: string | number): UseEngineOutputsResult {
  const [outputs, setOutputs] = useState<EngineOutputsResponse | null>(null);
  const previousRef = useRef<EngineOutputsResponse | null>(null);
  const [previous, setPrevious] = useState<EngineOutputsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [settled, setSettled] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastRunAt, setLastRunAt] = useState<Date | null>(null);
  // QA round 6 review pass 2 (F9) — the deal id this hook currently serves. A
  // response for another id (the deal was switched while its fetch was in
  // flight) is dropped, never written over the new deal's state.
  const activeIdRef = useRef<string>(String(dealId));

  // F9 — a deal switch without a remount starts over: `settled` false and no
  // outputs, so no consumer prints the previous deal's figures (the Market
  // tab's index span, the Index Analysis subtitle). Review pass 3 (F18): the
  // reset happens DURING RENDER (React's setState-in-render pattern), not in a
  // passive effect, so even the first committed frame for the new id never
  // carries the old deal — and this render's own return is nulled too, in
  // case React commits it before the re-render. F21: `loading` is reset as
  // well — a stale request's finally will not clear it for a non-active id.
  const currentId = String(dealId);
  const [servedId, setServedId] = useState(currentId);
  const switching = servedId !== currentId;
  if (switching) {
    // State only — review pass 4 (F23): no ref is written during render. A
    // render can be thrown away before it commits (an interrupted A→B→A
    // transition); a ref moved to B in that render would outlive it and every
    // later refresh for the committed A would be dropped as "stale" (loading
    // stuck true). The refs are re-synced in commit-phase code below.
    setServedId(currentId);
    setSettled(false);
    setOutputs(null);
    setPrevious(null);
    setError(null);
    setLastRunAt(null);
    setLoading(false);
  }

  // F23 — commit-phase ref sync: the id this committed tree serves, and the
  // "previous" snapshot belongs to it alone. Review pass 5 (F32): a LAYOUT
  // effect — synchronous in the commit, before paint. A passive effect runs
  // after paint (a Next.js navigation is a transition), and a response for the
  // previous deal landing between the commit and that flush saw the ref still
  // on the old id and wrote the old deal's outputs, settled, under the new one.
  useLayoutEffect(() => {
    if (activeIdRef.current !== currentId) previousRef.current = null;
    activeIdRef.current = currentId;
  }, [currentId]);

  const refresh = useCallback(async () => {
    const id = String(dealId);
    // Review pass 6 (F39) — `refresh` is a closure over ITS render's id. The
    // committed id is written by the layout effect above, so a refresh whose
    // id is not the committed one is stale — a consumer's held `refresh`
    // (GroundedWorksheet's `await refresh()` after a run, ReturnsTab's Retry)
    // or the previous deal's subscription firing before its cleanup — and is
    // dropped. It used to promote its id back onto the ref: the new deal's
    // response was then dropped as stale, loading stuck, and the old deal's
    // outputs landed under the new id. (F23's discarded-render case needs no
    // re-sync here: a render that never committed never ran the layout effect,
    // so the ref still names the committed id.)
    if (activeIdRef.current !== id) return;
    if (!isWorkerConnected() || !dealId) {
      // F21 — nothing to fetch for this id: nothing is loading either.
      setLoading(false);
      setSettled(true);
      return;
    }
    setLoading(true);
    try {
      const data = await api.engines.getAll(id);
      if (activeIdRef.current !== id) return; // stale: the deal changed meanwhile
      setError(null);
      // Snapshot previous before swapping.
      setPrevious(previousRef.current);
      previousRef.current = data;
      setOutputs(data);
      const latest = Math.max(
        0,
        ...Object.values(data.engines || {}).map((o: EngineOutputResponse) =>
          o?.completed_at ? new Date(o.completed_at).getTime() : 0,
        ),
      );
      if (latest > 0) setLastRunAt(new Date(latest));
    } catch (err: unknown) {
      if (activeIdRef.current !== id) return; // stale failure: not this deal's
      // Keep the last good snapshot on screen, and say the refresh failed —
      // a failed read is never dressed up as "model not run".
      setError(userMessage(err));
    } finally {
      // A stale request settles nothing: the new id's own refresh owns
      // `loading` and `settled` from here.
      if (activeIdRef.current === id) {
        setLoading(false);
        setSettled(true);
      }
    }
  }, [dealId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Cross-component refresh: when `useEngineRun` finishes, every mounted
  // consumer for this deal re-fetches.
  useEffect(() => {
    if (!dealId) return;
    return subscribeEngineOutputs(String(dealId), () => {
      void refresh();
    });
  }, [dealId, refresh]);

  if (switching) {
    // F18 — this very render is for the new id: nothing of the old deal leaves the hook.
    return { outputs: null, previous: null, loading: false, settled: false, error: null, lastRunAt: null, refresh };
  }
  return { outputs, previous, loading, settled, error, lastRunAt, refresh };
}

export function useEngineRunHistory(dealId: string | number): EngineRunRecord[] {
  const [, force] = useState(0);
  useEffect(() => {
    if (!dealId) return;
    return subscribeHistory(String(dealId), () => force((n) => n + 1));
  }, [dealId]);
  return getEngineRunHistory(String(dealId));
}

// ────────────────────────────────────────────────────────────────────
// Field accessor — outputs from the worker are loosely-typed JSON, so
// we expose a tiny safe getter; an absent field is `undefined` and the
// caller renders "—".
// ────────────────────────────────────────────────────────────────────

export function getEngineField<T = unknown>(
  outputs: EngineOutputsResponse | null,
  engine: EngineName,
  ...path: string[]
): T | undefined {
  if (!outputs) return undefined;
  const row = outputs.engines?.[engine];
  if (!row || !row.outputs) return undefined;
  let cur: unknown = row.outputs;
  for (const p of path) {
    if (cur && typeof cur === 'object' && p in (cur as Record<string, unknown>)) {
      cur = (cur as Record<string, unknown>)[p];
    } else {
      return undefined;
    }
  }
  return cur as T;
}
