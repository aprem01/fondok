/**
 * useHistoricalBaseline — `settled` contract (QA round 6 review, F7).
 *
 * The Market tab gates the Index Analysis series span on "the baseline inputs
 * are known". `loading` starts false, so for one render a null baseline could
 * pass as "no documents"; `settled` starts false and flips true only once the
 * hook has an answer for this deal id — the fetch resolved (baseline or null),
 * or there was nothing to fetch (no id, worker off, numeric mock id). It resets
 * when the id changes.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

const historicalBaseline = vi.fn();
let connected = true;

vi.mock('@/lib/api', () => ({
  api: { validation: { historicalBaseline: (...a: unknown[]) => historicalBaseline(...a) } },
  isWorkerConnected: () => connected,
}));

import { useHistoricalBaseline } from '@/lib/hooks/useHistoricalBaseline';

const BASELINE = { deal_id: 'deal-1', years: [], gaps: [], look_back_years: 3, coverage_pct: 0, walk: [] };

beforeEach(() => {
  historicalBaseline.mockReset();
  connected = true;
});

// QA round 6 review pass 2 (F11) — an aborted request for the previous id must
// not clear `loading` while the new id's request is still in flight.
describe('useHistoricalBaseline · loading across an id change', () => {
  it('keeps loading=true until the NEW id resolves, even though the old request aborted', async () => {
    const pending = new Map<string, (v: unknown) => void>();
    historicalBaseline.mockImplementation((id: string, signal?: AbortSignal) =>
      new Promise((resolve, reject) => {
        pending.set(id, resolve);
        signal?.addEventListener('abort', () => reject(Object.assign(new Error('aborted'), { name: 'AbortError' })));
      }),
    );
    const { result, rerender } = renderHook(({ id }: { id: string }) => useHistoricalBaseline(id), {
      initialProps: { id: 'deal-1' },
    });
    await waitFor(() => expect(result.current.loading).toBe(true));
    rerender({ id: 'deal-2' }); // aborts deal-1's request
    await waitFor(() => expect(pending.has('deal-2')).toBe(true));
    await new Promise((r) => setTimeout(r, 20));
    // The failure scenario: the aborted request's finally used to flip loading false here.
    expect(result.current.loading).toBe(true);
    expect(result.current.settled).toBe(false);
    pending.get('deal-2')!(BASELINE);
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.loading).toBe(false);
  });

  it('a switch to an id with nothing to fetch clears loading itself', async () => {
    historicalBaseline.mockReturnValue(new Promise(() => {}));
    const { result, rerender } = renderHook(({ id }: { id: string | null }) => useHistoricalBaseline(id), {
      initialProps: { id: 'deal-1' as string | null },
    });
    await waitFor(() => expect(result.current.loading).toBe(true));
    rerender({ id: null });
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.loading).toBe(false);
  });
});

describe('useHistoricalBaseline · settled', () => {
  it('starts unsettled with a null baseline and settles once the fetch resolves', async () => {
    let resolve!: (v: unknown) => void;
    historicalBaseline.mockReturnValue(new Promise((r) => { resolve = r; }));
    const { result } = renderHook(() => useHistoricalBaseline('deal-1'));
    // The failure scenario: before the request lands the baseline is null but
    // NOT settled — a consumer must not read this as "no documents".
    expect(result.current.settled).toBe(false);
    expect(result.current.baseline).toBeNull();
    await waitFor(() => expect(result.current.loading).toBe(true));
    expect(result.current.settled).toBe(false);
    resolve(BASELINE);
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.baseline).toEqual(BASELINE);
    expect(result.current.loading).toBe(false);
  });

  it('settles (with a null baseline) when the fetch fails', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    historicalBaseline.mockRejectedValue(new Error('worker down'));
    const { result } = renderHook(() => useHistoricalBaseline('deal-1'));
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.baseline).toBeNull();
    expect(result.current.loading).toBe(false);
    warn.mockRestore();
  });

  it('settles immediately when there is nothing to fetch: no id, worker off, numeric mock id', async () => {
    const { result: noId } = renderHook(() => useHistoricalBaseline(null));
    await waitFor(() => expect(noId.current.settled).toBe(true));
    expect(noId.current.baseline).toBeNull();

    connected = false;
    const { result: off } = renderHook(() => useHistoricalBaseline('deal-1'));
    await waitFor(() => expect(off.current.settled).toBe(true));
    expect(historicalBaseline).not.toHaveBeenCalled();
    connected = true;

    const { result: mock } = renderHook(() => useHistoricalBaseline('42'));
    await waitFor(() => expect(mock.current.settled).toBe(true));
    expect(historicalBaseline).not.toHaveBeenCalled();
  });

  it('resets to unsettled when the deal id changes and settles again for the new id', async () => {
    const pending = new Map<string, (v: unknown) => void>();
    historicalBaseline.mockImplementation((id: string) => new Promise((r) => { pending.set(id, r); }));
    const { result, rerender } = renderHook(({ id }: { id: string }) => useHistoricalBaseline(id), {
      initialProps: { id: 'deal-1' },
    });
    await waitFor(() => expect(pending.has('deal-1')).toBe(true));
    pending.get('deal-1')!(BASELINE);
    await waitFor(() => expect(result.current.settled).toBe(true));

    rerender({ id: 'deal-2' });
    await waitFor(() => expect(pending.has('deal-2')).toBe(true));
    expect(result.current.settled).toBe(false);
    pending.get('deal-2')!({ ...BASELINE, deal_id: 'deal-2' });
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.baseline).toEqual({ ...BASELINE, deal_id: 'deal-2' });
  });
});
