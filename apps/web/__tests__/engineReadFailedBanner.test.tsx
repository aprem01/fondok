/**
 * FON-132 — a failed engine re-read is said out loud.
 *
 * `useEngineOutputs` keeps its last good snapshot when a later fetch fails and
 * sets `error`. Only the no-data case had an error state, so once an envelope
 * had loaded, a later 5xx / timeout was invisible: tabs went on showing the
 * previous run's figures and nothing said the refresh failed.
 *
 * Locked here (the REAL hook against a mocked worker client):
 *   1. a re-fetch that fails after a good read raises ONE page-level banner,
 *      and the good read's figures stay on screen;
 *   2. Retry re-fetches every mounted consumer (each holds its own snapshot),
 *      is disabled with a busy label while in flight, clears the banner on
 *      success and leaves it up on another failure;
 *   3. a first load that fails with nothing in hand raises NO banner (the
 *      tabs' own read-failure states own that case);
 *   4. the time printed is the snapshot's own latest completion, formatted by
 *      the app's `fmtDateTime`; with no dated row it says "the last successful
 *      refresh" and prints no time at all;
 *   5. responses landing out of order never raise or clear it wrongly;
 *   6. an envelope with no figures in it (a never-run deal) raises nothing;
 *   7. a tab's own read-failure card Retry does what the banner's does.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import React from 'react';

const getAll = vi.fn();

vi.mock('@/lib/api', () => ({
  api: { engines: { getAll: (...a: unknown[]) => getAll(...a) } },
  isWorkerConnected: () => true,
  userMessage: (e: unknown) => (e instanceof Error ? e.message : String(e)),
}));

import {
  getEngineField,
  hasEngineFigures,
  notifyEngineOutputsChanged,
  refreshEngineOutputs,
  useEngineOutputs,
} from '@/lib/hooks/useEngineOutputs';
import { EngineOutputsError } from '@/components/project/EngineOutputsError';
import {
  ENGINE_READ_FAILED_UNDATED,
  EngineReadFailedBanner,
  engineReadFailedText,
} from '@/components/project/EngineReadFailedBanner';
import { fmtDateTime } from '@/lib/format';

const DEAL = 'deal-uuid-1';
const COMPLETED_AT = '2026-12-08T20:33:00Z';

function envelope(irr: number, completedAt: string | null = COMPLETED_AT) {
  return {
    deal_id: DEAL,
    engines: {
      returns: {
        deal_id: DEAL, engine: 'returns', status: 'complete', summary: '',
        outputs: { levered_irr: irr }, inputs: {}, error: null, runtime_ms: 1,
        started_at: null, completed_at: completedAt, run_id: 'r1',
      },
    },
  };
}

/** A stand-in tab: its own hook instance, one figure, and the states a real
 *  tab distinguishes (loading / nothing read / a figure). */
function Tab({ id = DEAL, testid = 'tab' }: { id?: string; testid?: string }) {
  const { outputs, settled, error } = useEngineOutputs(id);
  const irr = getEngineField<number>(outputs, 'returns', 'levered_irr');
  return (
    <div data-testid={testid}>
      {!settled ? 'loading' : irr != null ? `IRR ${irr}` : error ? 'nothing read' : 'not run'}
    </div>
  );
}

/** The page: the banner once, above whichever consumers are mounted. */
function Page({ children, id = DEAL }: { children: React.ReactNode; id?: string }) {
  return (
    <>
      <EngineReadFailedBanner dealId={id} />
      {children}
    </>
  );
}

const banner = () => screen.queryByTestId('engine-read-failed-banner');
const retryButton = () => screen.getByTestId('engine-read-failed-retry') as HTMLButtonElement;

/** Load once successfully, then fail the next re-fetch (a run finishing pokes
 *  every consumer — the path a real refresh takes). */
async function goodReadThenFailedRefresh(first: unknown = envelope(0.182)) {
  getAll.mockResolvedValueOnce(first);
  render(<Page><Tab /></Page>);
  await waitFor(() => expect(screen.getByTestId('tab').textContent).toBe('IRR 0.182'));
  expect(banner()).toBeNull();
  getAll.mockRejectedValueOnce(new Error('HTTP 503'));
  act(() => notifyEngineOutputsChanged(DEAL));
  await waitFor(() => expect(banner()).not.toBeNull());
}

beforeEach(() => { getAll.mockReset(); });
afterEach(cleanup);

describe('EngineReadFailedBanner · a re-fetch fails after a good read', () => {
  it('shows the banner, keeps the good read\'s figures on screen, and dates them with the snapshot\'s own completion time', async () => {
    await goodReadThenFailedRefresh();
    // The figures from the good read are still there — that is the whole point
    // of saying they are from an earlier read.
    expect(screen.getByTestId('tab').textContent).toBe('IRR 0.182');
    const text = screen.getByTestId('engine-read-failed-text').textContent;
    expect(text).toBe(`The latest refresh of this deal’s figures failed. Figures shown are from ${fmtDateTime(COMPLETED_AT)}.`);
    expect(text).toContain('12/8/2026');
    expect(banner()).toHaveAttribute('role', 'alert');
    expect(retryButton()).toHaveTextContent('Retry');
    expect(retryButton()).not.toBeDisabled();
    // One banner, never two.
    expect(screen.getAllByTestId('engine-read-failed-banner')).toHaveLength(1);
  });

  it('Retry re-fetches, is disabled with a busy label while in flight, and the banner clears when the retry succeeds', async () => {
    await goodReadThenFailedRefresh();
    let resolve!: (v: unknown) => void;
    getAll.mockImplementationOnce(() => new Promise((r) => { resolve = r; }));
    const before = getAll.mock.calls.length;
    fireEvent.click(retryButton());
    expect(getAll.mock.calls.length).toBe(before + 1);
    expect(getAll).toHaveBeenLastCalledWith(DEAL);
    await waitFor(() => expect(retryButton()).toBeDisabled());
    expect(retryButton()).toHaveTextContent('Retrying…');
    // A second click while in flight does not stack another fetch.
    fireEvent.click(retryButton());
    expect(getAll.mock.calls.length).toBe(before + 1);
    // Still up, still the earlier figures, until the retry lands.
    expect(screen.getByTestId('tab').textContent).toBe('IRR 0.182');
    await act(async () => { resolve(envelope(0.201)); });
    await waitFor(() => expect(banner()).toBeNull());
    expect(screen.getByTestId('tab').textContent).toBe('IRR 0.201');
  });

  it('the banner stays, with Retry usable again, when the retry fails too', async () => {
    await goodReadThenFailedRefresh();
    getAll.mockRejectedValueOnce(new Error('HTTP 503'));
    fireEvent.click(retryButton());
    await waitFor(() => expect(retryButton()).toHaveTextContent('Retrying…'));
    await waitFor(() => expect(retryButton()).not.toBeDisabled());
    expect(retryButton()).toHaveTextContent('Retry');
    expect(banner()).not.toBeNull();
    expect(screen.getByTestId('tab').textContent).toBe('IRR 0.182');
  });

  it('with no dated engine row it says "the last successful refresh" and prints no time', async () => {
    await goodReadThenFailedRefresh(envelope(0.182, null));
    const text = screen.getByTestId('engine-read-failed-text').textContent ?? '';
    expect(text).toBe('The latest refresh of this deal’s figures failed. Figures shown are from the last successful refresh.');
    expect(text).not.toMatch(/\d/);
  });
});

describe('EngineReadFailedBanner · no earlier good data', () => {
  it('a first load that fails raises no banner — the tab\'s own state owns it', async () => {
    getAll.mockRejectedValue(new Error('HTTP 500'));
    render(<Page><Tab /></Page>);
    await waitFor(() => expect(screen.getByTestId('tab').textContent).toBe('nothing read'));
    expect(banner()).toBeNull();
    // …and a second failed attempt still has nothing to call stale.
    act(() => notifyEngineOutputsChanged(DEAL));
    await waitFor(() => expect(getAll.mock.calls.length).toBe(2));
    expect(banner()).toBeNull();
  });

  it('a healthy read raises no banner', async () => {
    getAll.mockResolvedValue(envelope(0.182));
    render(<Page><Tab /></Page>);
    await waitFor(() => expect(screen.getByTestId('tab').textContent).toBe('IRR 0.182'));
    expect(banner()).toBeNull();
  });
});

describe('EngineReadFailedBanner · consumers each hold their own snapshot', () => {
  it('one banner for several failing consumers; Retry refreshes every one of them, and the banner waits for the last', async () => {
    getAll.mockResolvedValue(envelope(0.182));
    render(<Page><Tab testid="page-level" /><Tab testid="visible-tab" /></Page>);
    await waitFor(() => expect(screen.getByTestId('visible-tab').textContent).toBe('IRR 0.182'));
    await waitFor(() => expect(screen.getByTestId('page-level').textContent).toBe('IRR 0.182'));

    getAll.mockReset();
    getAll.mockRejectedValue(new Error('timeout'));
    act(() => notifyEngineOutputsChanged(DEAL));
    await waitFor(() => expect(banner()).not.toBeNull());
    await waitFor(() => expect(getAll.mock.calls.length).toBe(2));
    expect(screen.getAllByTestId('engine-read-failed-banner')).toHaveLength(1);

    // Retry: the first consumer recovers, the second fails again — the banner
    // stays, because one tab is still showing the earlier figures.
    getAll.mockReset();
    getAll.mockResolvedValueOnce(envelope(0.201)).mockRejectedValueOnce(new Error('timeout'));
    fireEvent.click(retryButton());
    await waitFor(() => expect(getAll.mock.calls.length).toBe(2));
    await waitFor(() => expect(retryButton()).not.toBeDisabled());
    expect(banner()).not.toBeNull();
    const shown = [screen.getByTestId('page-level').textContent, screen.getByTestId('visible-tab').textContent].sort();
    expect(shown).toEqual(['IRR 0.182', 'IRR 0.201']);

    // Retry again: the last one recovers and the banner goes.
    getAll.mockReset();
    getAll.mockResolvedValue(envelope(0.201));
    fireEvent.click(retryButton());
    await waitFor(() => expect(banner()).toBeNull());
    expect(screen.getByTestId('visible-tab').textContent).toBe('IRR 0.201');
    expect(screen.getByTestId('page-level').textContent).toBe('IRR 0.201');
  });

  it('a failing consumer that unmounts (its tab was left) takes the banner with it', async () => {
    getAll.mockResolvedValueOnce(envelope(0.182));
    const { rerender } = render(<Page><Tab /></Page>);
    await waitFor(() => expect(screen.getByTestId('tab').textContent).toBe('IRR 0.182'));
    getAll.mockRejectedValueOnce(new Error('HTTP 503'));
    act(() => notifyEngineOutputsChanged(DEAL));
    await waitFor(() => expect(banner()).not.toBeNull());
    rerender(<Page>{null}</Page>);
    await waitFor(() => expect(banner()).toBeNull());
  });

  it('another deal\'s failed read does not raise this deal\'s banner', async () => {
    getAll.mockResolvedValueOnce(envelope(0.182));
    render(<Page id="deal-other"><Tab /></Page>);
    await waitFor(() => expect(screen.getByTestId('tab').textContent).toBe('IRR 0.182'));
    getAll.mockRejectedValueOnce(new Error('HTTP 503'));
    act(() => notifyEngineOutputsChanged(DEAL));
    await waitFor(() => expect(getAll.mock.calls.length).toBe(2));
    expect(banner()).toBeNull();
  });
});

describe('engineReadFailedText', () => {
  it('never prints a time it does not have, and uses no em dash', () => {
    expect(engineReadFailedText(null)).toBe(`The latest refresh of this deal’s figures failed. ${ENGINE_READ_FAILED_UNDATED}`);
    expect(engineReadFailedText(new Date(NaN))).toBe(`The latest refresh of this deal’s figures failed. ${ENGINE_READ_FAILED_UNDATED}`);
    const dated = engineReadFailedText(new Date(COMPLETED_AT));
    expect(dated).toBe('The latest refresh of this deal’s figures failed. Figures shown are from 12/8/2026, 8:33 PM UTC.');
    for (const s of [dated, engineReadFailedText(null)]) expect(s).not.toMatch(/[—–]/);
  });
});

describe('EngineReadFailedBanner · rendered in one place', () => {
  it('the deal page renders it once, and no tab renders a second one', async () => {
    const fs = await import('node:fs');
    const path = await import('node:path');
    const src = path.resolve(__dirname, '..', 'src');
    const page = fs.readFileSync(path.join(src, 'app', 'projects', '[id]', 'page.tsx'), 'utf8');
    expect(page.match(/<EngineReadFailedBanner\b/g)).toHaveLength(1);
    const dir = path.join(src, 'components', 'project');
    const others = (fs.readdirSync(dir, { recursive: true }) as string[])
      .filter((f) => f.endsWith('.tsx') && !f.endsWith('EngineReadFailedBanner.tsx'))
      .filter((f) => fs.readFileSync(path.join(dir, f), 'utf8').includes('<EngineReadFailedBanner'));
    expect(others).toEqual([]);
  });
});

/** A fetch the test settles by hand. */
function deferred() {
  let resolve!: (v: unknown) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

// Review follow-up 1 — responses can land out of order. Only the most recently
// STARTED request may write outputs / error.
describe('useEngineOutputs · out-of-order responses', () => {
  it('a hung re-fetch that times out AFTER a newer Retry succeeded does not bring the banner back', async () => {
    await goodReadThenFailedRefresh();
    // A: a background re-fetch that hangs.
    const a = deferred();
    getAll.mockImplementationOnce(() => a.promise);
    act(() => notifyEngineOutputsChanged(DEAL));
    // B: the user's Retry, started later, succeeds.
    getAll.mockResolvedValueOnce(envelope(0.201));
    fireEvent.click(retryButton());
    await waitFor(() => expect(banner()).toBeNull());
    expect(screen.getByTestId('tab').textContent).toBe('IRR 0.201');
    // A finally times out. The latest read succeeded: no banner, figures kept.
    await act(async () => { a.reject(new Error('timeout')); });
    await act(async () => { await Promise.resolve(); });
    expect(banner()).toBeNull();
    expect(screen.getByTestId('tab').textContent).toBe('IRR 0.201');
  });

  it('an older success landing after a newer one does not overwrite the fresher outputs; every refresh() resolves and nothing is left loading', async () => {
    getAll.mockResolvedValueOnce(envelope(0.1));
    const { result } = renderHook(() => useEngineOutputs(DEAL));
    await waitFor(() => expect(result.current.settled).toBe(true));

    const a = deferred();
    const b = deferred();
    getAll.mockImplementationOnce(() => a.promise).mockImplementationOnce(() => b.promise);
    let pa!: Promise<void>;
    let pb!: Promise<void>;
    act(() => { pa = result.current.refresh(); });
    act(() => { pb = result.current.refresh(); });
    expect(result.current.loading).toBe(true);

    // The newer request lands first…
    await act(async () => { b.resolve(envelope(0.3)); await pb; });
    expect(getEngineField(result.current.outputs, 'returns', 'levered_irr')).toBe(0.3);
    expect(result.current.loading).toBe(false);
    // …then the older one. It is ignored, and its promise still resolves.
    await act(async () => { a.resolve(envelope(0.2)); await pa; });
    expect(getEngineField(result.current.outputs, 'returns', 'levered_irr')).toBe(0.3);
    expect(getEngineField(result.current.previous, 'returns', 'levered_irr')).toBe(0.1);
    expect(result.current.error).toBeNull();
    expect(result.current.loading).toBe(false);
    expect(result.current.settled).toBe(true);
  });

  it('an ignored older response does not clear `loading` while the newer request is still in flight', async () => {
    getAll.mockResolvedValueOnce(envelope(0.1));
    const { result } = renderHook(() => useEngineOutputs(DEAL));
    await waitFor(() => expect(result.current.settled).toBe(true));
    const a = deferred();
    const b = deferred();
    getAll.mockImplementationOnce(() => a.promise).mockImplementationOnce(() => b.promise);
    let pa!: Promise<void>;
    let pb!: Promise<void>;
    act(() => { pa = result.current.refresh(); });
    act(() => { pb = result.current.refresh(); });
    await act(async () => { a.reject(new Error('timeout')); await pa; });
    expect(result.current.error).toBeNull();
    expect(result.current.loading).toBe(true);
    await act(async () => { b.resolve(envelope(0.3)); await pb; });
    expect(result.current.loading).toBe(false);
    expect(getEngineField(result.current.outputs, 'returns', 'levered_irr')).toBe(0.3);
  });
});

// Review follow-up 3 — `GET /deals/{id}/engines` answers 200 with
// `engines: {}` for a deal whose model has never run (worker
// `list_engine_outputs` builds the map from whatever rows exist), and a
// queued / running / failed / not-applicable row carries no outputs. A
// non-null envelope is therefore not proof that a figure is on screen.
describe('EngineReadFailedBanner · an envelope with no figures in it', () => {
  const noFigures: Array<[string, unknown]> = [
    ['a never-run deal (engines: {})', { deal_id: DEAL, engines: {}, failures: [], stale_run: null }],
    ['only a failed row (outputs null)', {
      deal_id: DEAL,
      engines: { returns: { ...envelope(0).engines.returns, status: 'failed', outputs: null, completed_at: COMPLETED_AT } },
    }],
    ['only a not-applicable row (outputs {})', {
      deal_id: DEAL,
      engines: { partnership: { ...envelope(0).engines.returns, engine: 'partnership', status: 'not_applicable', outputs: {} } },
    }],
  ];
  it.each(noFigures)('%s, then a failed re-read: no banner — nothing stale is on screen', async (_label, first) => {
    getAll.mockResolvedValueOnce(first);
    render(<Page><Tab /></Page>);
    await waitFor(() => expect(screen.getByTestId('tab').textContent).toBe('not run'));
    getAll.mockRejectedValueOnce(new Error('HTTP 503'));
    act(() => notifyEngineOutputsChanged(DEAL));
    await waitFor(() => expect(screen.getByTestId('tab').textContent).toBe('nothing read'));
    expect(banner()).toBeNull();
  });

  it('hasEngineFigures reads the rows, not the envelope', () => {
    expect(hasEngineFigures(null)).toBe(false);
    for (const [, env] of noFigures) expect(hasEngineFigures(env as never)).toBe(false);
    expect(hasEngineFigures(envelope(0.182) as never)).toBe(true);
  });
});

// Review follow-up 2 — a tab opened while the worker is still down shows its
// own first-load read-failure card under the banner. Both Retry buttons must
// do the same thing: refresh every consumer for the deal.
describe('EngineReadFailedBanner · a tab\'s own read-failure card under the banner', () => {
  /** A stand-in for Returns / Cash Flow / Scenario / Partnership: the shared
   *  card when nothing is in hand, wired the way those tabs wire it. */
  function TabWithCard({ id = DEAL }: { id?: string }) {
    const { outputs, error } = useEngineOutputs(id);
    const irr = getEngineField<number>(outputs, 'returns', 'levered_irr');
    if (error != null && outputs == null) {
      return <EngineOutputsError error={error} onRetry={() => refreshEngineOutputs(id)} what="the returns" />;
    }
    return <div data-testid="opened-tab">{irr != null ? `IRR ${irr}` : 'not run'}</div>;
  }

  async function bannerUpThenOpenATab() {
    getAll.mockResolvedValueOnce(envelope(0.182));
    // Both slots from the start, so opening the tab does not remount the
    // page-level consumer.
    const tree = (open: boolean) => (
      <Page><Tab testid="page-level" />{open ? <TabWithCard /> : null}</Page>
    );
    const view = render(tree(false));
    await waitFor(() => expect(screen.getByTestId('page-level').textContent).toBe('IRR 0.182'));
    getAll.mockRejectedValueOnce(new Error('HTTP 503'));
    act(() => notifyEngineOutputsChanged(DEAL));
    await waitFor(() => expect(banner()).not.toBeNull());
    // The worker is still down when the tab opens: its first load fails.
    getAll.mockRejectedValueOnce(new Error('HTTP 503'));
    view.rerender(tree(true));
    await waitFor(() => expect(screen.getByTestId('engine-outputs-error')).toBeInTheDocument());
    expect(banner()).not.toBeNull();
    getAll.mockReset();
    getAll.mockResolvedValue(envelope(0.201));
  }

  it('the card\'s Retry clears the banner too', async () => {
    await bannerUpThenOpenATab();
    fireEvent.click(within(screen.getByTestId('engine-outputs-error')).getByRole('button', { name: /retry/i }));
    await waitFor(() => expect(banner()).toBeNull());
    expect(screen.queryByTestId('engine-outputs-error')).toBeNull();
    expect(screen.getByTestId('opened-tab').textContent).toBe('IRR 0.201');
    expect(screen.getByTestId('page-level').textContent).toBe('IRR 0.201');
  });

  it('the banner\'s Retry clears the card too', async () => {
    await bannerUpThenOpenATab();
    fireEvent.click(retryButton());
    await waitFor(() => expect(banner()).toBeNull());
    expect(screen.queryByTestId('engine-outputs-error')).toBeNull();
    expect(screen.getByTestId('opened-tab').textContent).toBe('IRR 0.201');
  });
});
