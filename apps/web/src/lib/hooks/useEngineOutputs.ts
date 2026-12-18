'use client';

import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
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
/** An outputs subscriber may hand back its re-fetch, so a caller that needs to
 *  know when every consumer has settled (`refreshEngineOutputs`) can wait. */
type RefreshListener = () => void | Promise<void>;
const listeners = new Map<string, Set<RefreshListener>>();

export function subscribeEngineOutputs(dealId: string, fn: RefreshListener): () => void {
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
  bucket?.forEach((fn) => { void fn(); });
}

/**
 * FON-132 — re-fetch every mounted `useEngineOutputs(dealId)` consumer and
 * resolve once all of them have settled. Each consumer holds its own snapshot
 * (the page, the visible tab, its sections), so a Retry has to reach all of
 * them, not one. A consumer's refresh never rejects: a failure lands in its
 * `error`.
 */
export async function refreshEngineOutputs(dealId: string): Promise<void> {
  const bucket = listeners.get(String(dealId));
  if (!bucket) return;
  await Promise.all(Array.from(bucket, (fn) => Promise.resolve(fn()).catch(() => undefined)));
}

// ────────────────────────────────────────────────────────────────────
// FON-132 — failed re-reads. Every consumer keeps its last good snapshot when
// a later fetch fails, so its tab goes on showing the earlier run's figures.
// Each one reports that state here, and ONE page-level banner
// (`EngineReadFailedBanner`) says so whichever consumer it happened to.
// ────────────────────────────────────────────────────────────────────

/**
 * Whether an envelope carries any figure at all. `GET /deals/{id}/engines`
 * answers 200 with `engines: {}` for a deal whose model has never run, and a
 * queued / running / failed / not-applicable row has `outputs` null or empty,
 * so a non-null envelope is not proof that a figure is on screen.
 */
export function hasEngineFigures(outputs: EngineOutputsResponse | null | undefined): boolean {
  return Object.values(outputs?.engines ?? {}).some(
    (row) => row?.outputs != null && typeof row.outputs === 'object' && Object.keys(row.outputs).length > 0,
  );
}

interface ConsumerReadState {
  /** The last fetch failed AND an earlier snapshot WITH FIGURES is still on screen. */
  failedWithData: boolean;
  lastRunAt: Date | null;
}

export interface EngineReadFailure {
  /** At least one mounted consumer is showing figures from before a failed read. */
  failed: boolean;
  /** When the figures still on screen were produced; null when not known. */
  lastRunAt: Date | null;
}

const NO_READ_FAILURE: EngineReadFailure = Object.freeze({ failed: false, lastRunAt: null });
const readStates = new Map<string, Map<symbol, ConsumerReadState>>();
const readSummaries = new Map<string, EngineReadFailure>();
const readListeners = new Map<string, Set<Listener>>();

function summarizeReads(key: string): EngineReadFailure {
  const failing = Array.from(readStates.get(key)?.values() ?? []).filter((s) => s.failedWithData);
  if (failing.length === 0) return NO_READ_FAILURE;
  // The time printed must be true of everything stale on screen: unknown for
  // any failing consumer means unknown, otherwise the oldest snapshot's.
  let oldest: Date | null = failing[0].lastRunAt;
  for (const s of failing) {
    if (!s.lastRunAt) { oldest = null; break; }
    if (oldest && s.lastRunAt < oldest) oldest = s.lastRunAt;
  }
  return { failed: true, lastRunAt: oldest };
}

function publishReads(key: string): void {
  const next = summarizeReads(key);
  const prev = readSummaries.get(key) ?? NO_READ_FAILURE;
  // Keep the snapshot referentially stable when nothing changed
  // (useSyncExternalStore compares by identity).
  if (prev.failed === next.failed && prev.lastRunAt?.getTime() === next.lastRunAt?.getTime()) return;
  if (next.failed) readSummaries.set(key, next);
  else readSummaries.delete(key);
  readListeners.get(key)?.forEach((fn) => fn());
}

function reportReadState(dealId: string, token: symbol, state: ConsumerReadState): void {
  let bucket = readStates.get(dealId);
  if (!bucket) {
    bucket = new Map();
    readStates.set(dealId, bucket);
  }
  bucket.set(token, state);
  publishReads(dealId);
}

function retractReadState(dealId: string, token: symbol): void {
  const bucket = readStates.get(dealId);
  if (!bucket) return;
  bucket.delete(token);
  if (bucket.size === 0) readStates.delete(dealId);
  publishReads(dealId);
}

function subscribeReads(dealId: string, fn: Listener): () => void {
  let bucket = readListeners.get(dealId);
  if (!bucket) {
    bucket = new Set();
    readListeners.set(dealId, bucket);
  }
  bucket.add(fn);
  return () => {
    bucket?.delete(fn);
    if (bucket && bucket.size === 0) readListeners.delete(dealId);
  };
}

/** Whether any mounted outputs consumer for this deal is showing an earlier
 *  run's figures because its latest read failed. */
export function useEngineReadFailure(dealId: string | number): EngineReadFailure {
  const key = String(dealId);
  const subscribe = useCallback((fn: Listener) => subscribeReads(key, fn), [key]);
  const get = useCallback(() => readSummaries.get(key) ?? NO_READ_FAILURE, [key]);
  return useSyncExternalStore(subscribe, get, () => NO_READ_FAILURE);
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
  // FON-132 — the number of the most recently STARTED request. Responses can
  // land out of order (a hung background re-fetch timing out after a Retry
  // already succeeded; an older success after a newer one), so only the
  // latest request may write outputs / previous / error. An older response is
  // ignored: its promise still resolves, and it settles nothing, because the
  // latest request owns `loading` and `settled`.
  const requestSeqRef = useRef(0);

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
    const seq = ++requestSeqRef.current;
    // This request still speaks for the hook: same deal, and nothing newer started.
    const current = () => activeIdRef.current === id && requestSeqRef.current === seq;
    if (!isWorkerConnected() || !dealId) {
      // F21 — nothing to fetch for this id: nothing is loading either.
      setLoading(false);
      setSettled(true);
      return;
    }
    setLoading(true);
    try {
      const data = await api.engines.getAll(id);
      if (!current()) return; // stale: the deal changed, or a newer request started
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
      if (!current()) return; // stale failure: not this deal's, or superseded
      // Keep the last good snapshot on screen, and say the refresh failed —
      // a failed read is never dressed up as "model not run".
      setError(userMessage(err));
    } finally {
      // A stale request settles nothing: the new id's own refresh — or the
      // newer request for this id — owns `loading` and `settled` from here.
      if (current()) {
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
    return subscribeEngineOutputs(String(dealId), () => refresh());
  }, [dealId, refresh]);

  // FON-132 — tell the page-level banner when this consumer is showing an
  // earlier run's figures because its latest read failed. An envelope with no
  // figures in it (a never-run deal's `engines: {}`) leaves nothing stale on
  // screen, so it raises nothing. Two effects on
  // purpose: the report has no cleanup, so a state change never passes
  // through "not failing" (which would unmount the banner mid-retry); the
  // entry is withdrawn only on unmount or a deal switch.
  const [readToken] = useState(() => Symbol('engine-outputs-consumer'));
  const failedWithData = !switching && error != null && hasEngineFigures(outputs);
  const reportedLastRunAt = switching ? null : lastRunAt;
  useEffect(() => {
    if (!currentId) return;
    reportReadState(currentId, readToken, { failedWithData, lastRunAt: reportedLastRunAt });
  }, [currentId, readToken, failedWithData, reportedLastRunAt]);
  useEffect(() => {
    if (!currentId) return;
    return () => retractReadState(currentId, readToken);
  }, [currentId, readToken]);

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
