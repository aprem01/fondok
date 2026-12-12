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
