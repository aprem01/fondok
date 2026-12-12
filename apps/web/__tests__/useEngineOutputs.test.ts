/**
 * useEngineOutputs — `settled` contract (Sam QA 9/9 follow-up).
 *
 * PLTab holds a loading skeleton until the first outputs fetch settles, so
 * "No P&L output yet" is never shown while the payload is still in flight.
 * `settled` must flip true on success, on failure, and immediately when the
 * worker is not connected (so nothing waits forever).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, renderHook, waitFor } from '@testing-library/react';
import React from 'react';

const getAll = vi.fn();
let connected = true;

vi.mock('@/lib/api', () => ({
  api: { engines: { getAll: (...a: unknown[]) => getAll(...a) } },
  isWorkerConnected: () => connected,
  userMessage: (e: unknown) => (e instanceof Error ? e.message : String(e)),
}));

import { notifyEngineOutputsChanged, useEngineOutputs } from '@/lib/hooks/useEngineOutputs';

beforeEach(() => {
  getAll.mockReset();
  connected = true;
});

/** A commit heavier than the Scheduler's 5 ms frame: React then yields before
 *  flushing that commit's passive effects (a later macrotask), and the
 *  microtasks already queued — a resolved fetch — run in between. That is the
 *  window a real, heavy Market-tab commit opens. */
function spinPastSchedulerFrame(ms = 12): void {
  const t0 = performance.now();
  while (performance.now() - t0 < ms) { /* busy */ }
}

// QA round 6 review pass 5 (F32) — the active-id ref is re-synced in the COMMIT
// phase (useLayoutEffect), not in a passive effect. A Next.js navigation is a
// transition: React commits the new deal's frame, paints, and flushes passive
// effects later. A response for the previous deal landing in that window used
// to see the ref still on the old id and write the old deal's outputs — as
// settled — into the component now serving the new one.
describe('useEngineOutputs · a response for the previous id between the new id\'s commit and its passive effects', () => {
  it('is dropped: the committed frame for B never shows A\'s outputs as settled', async () => {
    const dataA = { deal_id: 'deal-A', engines: {} };
    let resolveA!: (v: unknown) => void;
    getAll.mockImplementation((id: string) =>
      id === 'deal-A' ? new Promise((r) => { resolveA = r; }) : new Promise(() => {}),
    );
    let setId!: (v: string) => void;
    function Probe({ id }: { id: string }) {
      const r = useEngineOutputs(id);
      // A's response lands in the very commit that first paints B — before any
      // passive effect of that commit has run.
      React.useLayoutEffect(() => {
        if (id !== 'deal-B') return;
        resolveA(dataA);
        spinPastSchedulerFrame();
      }, [id]);
      return React.createElement('span', { 'data-testid': 'probe' }, `${id}|${r.outputs?.deal_id ?? 'none'}|${r.settled}|${r.loading}`);
    }
    function Host() {
      const [id, set] = React.useState('deal-A');
      setId = set;
      return React.createElement(Probe, { id });
    }
    const { getByTestId } = render(React.createElement(Host));
    await waitFor(() => expect(getAll).toHaveBeenCalledWith('deal-A'));

    // The switch is scheduled OUTSIDE act, as a transition — so React paints B
    // and flushes that commit's passive effects on its own, later, schedule.
    const g = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
    const prevActEnv = g.IS_REACT_ACT_ENVIRONMENT;
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {});
    g.IS_REACT_ACT_ENVIRONMENT = false;
    try {
      React.startTransition(() => setId('deal-B'));
      await waitFor(() => expect(getByTestId('probe').textContent).toMatch(/^deal-B\|/));
      await new Promise((r) => setTimeout(r, 30));
    } finally {
      g.IS_REACT_ACT_ENVIRONMENT = prevActEnv;
      quiet.mockRestore();
    }
    // The failure scenario: "deal-B|deal-A|true|…" — A's outputs, settled, under B.
    expect(getByTestId('probe').textContent).toBe('deal-B|none|false|true');
  });
});

// QA round 6 review pass 6 (F39) — `refresh` is a closure over its render's id;
// a consumer can hold one (GroundedWorksheet's `await refresh()` after a run,
// ReturnsTab's Retry, the previous deal's subscription before its cleanup) and
// call it after a deal switch. It used to promote its own id back onto the
// active-id ref: the new deal's response was then dropped as stale, loading
// stuck, and the old deal's outputs landed under the new id.
describe('useEngineOutputs · a stale refresh captured for the previous id', () => {
  it('changes nothing for the new id: it fetches nothing, and B\'s own response still lands', async () => {
    const pending = new Map<string, (v: unknown) => void>();
    getAll.mockImplementation((id: string) => new Promise((r) => { pending.set(id, r); }));
    const { result, rerender } = renderHook(({ id }: { id: string }) => useEngineOutputs(id), {
      initialProps: { id: 'deal-A' },
    });
    await waitFor(() => expect(pending.has('deal-A')).toBe(true));
    const staleRefresh = result.current.refresh; // held by a consumer
    pending.get('deal-A')!({ deal_id: 'deal-A', engines: {} });
    await waitFor(() => expect(result.current.settled).toBe(true));

    rerender({ id: 'deal-B' });
    await waitFor(() => expect(pending.has('deal-B')).toBe(true));
    getAll.mockClear();
    act(() => { void staleRefresh(); }); // after B's commit
    await new Promise((r) => setTimeout(r, 10));
    // The failure scenario: the stale refresh re-fetched A and moved the ref back to A.
    expect(getAll).not.toHaveBeenCalled();
    expect(result.current.settled).toBe(false);
    expect(result.current.loading).toBe(true);

    pending.get('deal-B')!({ deal_id: 'deal-B', engines: {} });
    // … so B's response was dropped and loading stuck. Now it lands.
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.outputs?.deal_id).toBe('deal-B');
    expect(result.current.loading).toBe(false);
    // And a late A response (had the stale refresh fetched) could not land either.
    pending.get('deal-A')?.({ deal_id: 'deal-A', engines: {}, late: true });
    await new Promise((r) => setTimeout(r, 10));
    expect(result.current.outputs?.deal_id).toBe('deal-B');
  });
});

// QA round 6 review pass 4 (F23) — a render that never commits (an interrupted
// A→B→A transition) must leave no trace: refs are only written in commit-phase
// code (effects / refresh), so the committed tree's refreshes keep landing.
describe('useEngineOutputs · a discarded render for another id', () => {
  it('after B\'s render is thrown away, a refresh for the committed A still updates A\'s outputs', async () => {
    let fetches = 0;
    getAll.mockImplementation(async (id: string) => ({ deal_id: id, engines: {}, n: ++fetches }));
    let suspendOnce = true;
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    let setId!: (v: string) => void;
    let startTransition!: (fn: () => void) => void;
    function Probe({ id }: { id: string }) {
      const r = useEngineOutputs(id);
      if (id === 'deal-B' && suspendOnce) {
        suspendOnce = false;
        throw gate; // B's render is suspended inside a transition → never committed
      }
      return React.createElement('span', { 'data-testid': 'probe' }, `${r.outputs?.deal_id ?? 'none'}|${(r.outputs as { n?: number } | null)?.n ?? 0}|${r.settled}|${r.loading}`);
    }
    function Host() {
      const [id, set] = React.useState('deal-A');
      const [, start] = React.useTransition();
      setId = set;
      startTransition = start;
      return React.createElement(React.Suspense, { fallback: 'fb' }, React.createElement(Probe, { id }));
    }
    const { getByTestId } = render(React.createElement(Host));
    await waitFor(() => expect(getByTestId('probe').textContent).toBe('deal-A|1|true|false'));

    // A→B inside a transition (B suspends, nothing commits), then straight back to A.
    act(() => { startTransition(() => setId('deal-B')); });
    act(() => { setId('deal-A'); });
    release();
    await waitFor(() => expect(getByTestId('probe').textContent).toBe('deal-A|1|true|false'));

    // The failure scenario: a refresh for the committed id was dropped as "stale"
    // because the discarded render had moved the active-id ref to B.
    act(() => { notifyEngineOutputsChanged('deal-A'); });
    await waitFor(() => expect(getByTestId('probe').textContent).toMatch(/^deal-A\|[2-9]\|true\|false$/));
  });
});

// QA round 6 review pass 3 (F18 / F21) — the reset on an id change happens during
// render: the FIRST render for the new id (read synchronously by a render spy,
// before any effect flushes) already carries no outputs and settled=false.
describe('useEngineOutputs · the first render after an id change', () => {
  it('shows null outputs / settled=false / loading=false synchronously, before any effect runs', async () => {
    const seen: Array<{ id: string; outputs: unknown; settled: boolean; loading: boolean }> = [];
    function Probe({ id }: { id: string }) {
      const r = useEngineOutputs(id);
      seen.push({ id, outputs: r.outputs, settled: r.settled, loading: r.loading });
      return null;
    }
    const pending = new Map<string, (v: unknown) => void>();
    getAll.mockImplementation((id: string) => new Promise((r) => { pending.set(id, r); }));
    const { rerender } = render(React.createElement(Probe, { id: 'deal-1' }));
    await waitFor(() => expect(pending.has('deal-1')).toBe(true));
    pending.get('deal-1')!({ deal_id: 'deal-1', engines: {} });
    await waitFor(() => expect(seen.at(-1)?.settled).toBe(true));
    expect(seen.at(-1)?.outputs).toEqual({ deal_id: 'deal-1', engines: {} });

    rerender(React.createElement(Probe, { id: 'deal-2' }));
    // Every render spied for deal-2 — the very first one included — is clean.
    const forDeal2 = seen.filter((s) => s.id === 'deal-2');
    expect(forDeal2.length).toBeGreaterThan(0);
    for (const s of forDeal2) {
      expect(s.outputs).toBeNull();
      expect(s.settled).toBe(false);
    }
    expect(forDeal2[0].loading).toBe(false);
  });

  it('F21 — the id flips to "" while a fetch is in flight: loading false, settled true', async () => {
    const pending = new Map<string, (v: unknown) => void>();
    getAll.mockImplementation((id: string) => new Promise((r) => { pending.set(id, r); }));
    const { result, rerender } = renderHook(({ id }: { id: string }) => useEngineOutputs(id), {
      initialProps: { id: 'deal-1' },
    });
    await waitFor(() => expect(result.current.loading).toBe(true));
    rerender({ id: '' });
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.loading).toBe(false);
    expect(result.current.outputs).toBeNull();
    // The old request landing later changes nothing.
    pending.get('deal-1')!({ deal_id: 'deal-1', engines: {} });
    await new Promise((r) => setTimeout(r, 20));
    expect(result.current.loading).toBe(false);
    expect(result.current.outputs).toBeNull();
  });
});

// QA round 6 review pass 2 (F9) — a deal switch without a remount must not show
// the previous deal's outputs as settled for the new id.
describe('useEngineOutputs · deal id change', () => {
  it('resets settled and clears outputs when the id changes, then settles again for the new id', async () => {
    const pending = new Map<string, (v: unknown) => void>();
    getAll.mockImplementation((id: string) => new Promise((r) => { pending.set(id, r); }));
    const { result, rerender } = renderHook(({ id }: { id: string }) => useEngineOutputs(id), {
      initialProps: { id: 'deal-1' },
    });
    await waitFor(() => expect(pending.has('deal-1')).toBe(true));
    pending.get('deal-1')!({ deal_id: 'deal-1', engines: {} });
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.outputs?.deal_id).toBe('deal-1');

    rerender({ id: 'deal-2' });
    // The failure scenario: for the first render(s) of the new id the hook used
    // to report settled=true with deal-1's outputs still in hand.
    await waitFor(() => expect(pending.has('deal-2')).toBe(true));
    expect(result.current.settled).toBe(false);
    expect(result.current.outputs).toBeNull();
    pending.get('deal-2')!({ deal_id: 'deal-2', engines: {} });
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.outputs?.deal_id).toBe('deal-2');
    expect(result.current.loading).toBe(false);
  });

  it('a late response for the previous id is dropped — it never settles or populates the new id', async () => {
    const pending = new Map<string, (v: unknown) => void>();
    getAll.mockImplementation((id: string) => new Promise((r) => { pending.set(id, r); }));
    const { result, rerender } = renderHook(({ id }: { id: string }) => useEngineOutputs(id), {
      initialProps: { id: 'deal-1' },
    });
    await waitFor(() => expect(pending.has('deal-1')).toBe(true));
    rerender({ id: 'deal-2' });
    await waitFor(() => expect(pending.has('deal-2')).toBe(true));
    pending.get('deal-1')!({ deal_id: 'deal-1', engines: {} }); // arrives after the switch
    await new Promise((r) => setTimeout(r, 20));
    expect(result.current.settled).toBe(false);
    expect(result.current.outputs).toBeNull();
    expect(result.current.loading).toBe(true);
    pending.get('deal-2')!({ deal_id: 'deal-2', engines: {} });
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.outputs?.deal_id).toBe('deal-2');
  });
});

describe('useEngineOutputs · settled', () => {
  it('starts unsettled, settles with outputs after a successful fetch', async () => {
    let resolve!: (v: unknown) => void;
    getAll.mockReturnValue(new Promise((r) => { resolve = r; }));
    const { result } = renderHook(() => useEngineOutputs('deal-1'));
    expect(result.current.settled).toBe(false);
    expect(result.current.outputs).toBeNull();
    resolve({ deal_id: 'deal-1', engines: {} });
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.outputs).toEqual({ deal_id: 'deal-1', engines: {} });
    expect(result.current.loading).toBe(false);
  });

  it('settles (with null outputs) when the fetch fails — the empty state is then truthful', async () => {
    getAll.mockRejectedValue(new Error('worker down'));
    const { result } = renderHook(() => useEngineOutputs('deal-1'));
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.outputs).toBeNull();
    expect(result.current.loading).toBe(false);
  });

  it('a failed fetch lands in `error` — distinct from "model not run" (null outputs, no error)', async () => {
    getAll.mockRejectedValue(new TypeError('Failed to fetch'));
    const { result } = renderHook(() => useEngineOutputs('deal-1'));
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.error).toEqual(expect.any(String));
    expect(result.current.outputs).toBeNull();
  });

  it('a later successful refresh clears the error and keeps the outputs', async () => {
    getAll.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const { result } = renderHook(() => useEngineOutputs('deal-1'));
    await waitFor(() => expect(result.current.error).not.toBeNull());
    getAll.mockResolvedValue({ deal_id: 'deal-1', engines: {} });
    await result.current.refresh();
    await waitFor(() => expect(result.current.error).toBeNull());
    expect(result.current.outputs).toEqual({ deal_id: 'deal-1', engines: {} });
  });

  it('a healthy fetch that returns nothing has NO error — that is "model not run"', async () => {
    getAll.mockResolvedValue({ deal_id: 'deal-1', engines: {} });
    const { result } = renderHook(() => useEngineOutputs('deal-1'));
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.error).toBeNull();
  });

  it('settles immediately when the worker is not connected (never waits forever)', async () => {
    connected = false;
    const { result } = renderHook(() => useEngineOutputs('deal-1'));
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(getAll).not.toHaveBeenCalled();
  });
});
