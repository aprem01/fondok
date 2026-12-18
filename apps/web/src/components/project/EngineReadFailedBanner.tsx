'use client';

/**
 * EngineReadFailedBanner (FON-132) — says out loud that the figures on screen
 * are from an earlier read, because the latest one failed.
 *
 * The defect it exists for: `useEngineOutputs` keeps its last good snapshot
 * when a later fetch fails (a 5xx, a timeout), and only the no-data case had
 * an error state. So after a first good load a failed refresh was invisible:
 * every tab went on showing the previous run's figures and nothing said so.
 *
 * Page-level, and ONE banner: each tab (and several sections inside a tab)
 * calls the hook itself and holds its own snapshot, so the hook reports a
 * failed re-read to a per-deal registry and this banner reads that. Retry
 * re-fetches every mounted consumer, so whatever the visible tab shows is
 * refreshed, and the banner clears once none of them is still failing.
 *
 * Nothing loaded yet is NOT this banner's case: the tabs' own read-failure
 * and empty states cover a first load that failed. Neither is an envelope
 * with no figures in it (a never-run deal answers `engines: {}`): nothing
 * stale is on screen, so the banner would be claiming figures that are not
 * there. Those tabs' read-failure cards call the same deal-wide refresh, so
 * their Retry and this one do the same thing.
 */

import { useState } from 'react';
import { AlertTriangle, Loader2, RefreshCw } from 'lucide-react';
import { Card } from '@/components/ui/Card';
import { fmtDateTime } from '@/lib/format';
import { refreshEngineOutputs, useEngineReadFailure } from '@/lib/hooks/useEngineOutputs';

export const ENGINE_READ_FAILED_HEADLINE = 'The latest refresh of this deal’s figures failed.';
/** No dated engine row in the snapshot: say so, never a made-up time. */
export const ENGINE_READ_FAILED_UNDATED = 'Figures shown are from the last successful refresh.';
export const engineReadFailedDated = (lastRunAt: Date): string =>
  `Figures shown are from ${fmtDateTime(lastRunAt)}.`;

/** The banner's one sentence pair. */
export function engineReadFailedText(lastRunAt: Date | null): string {
  const known = lastRunAt != null && Number.isFinite(lastRunAt.getTime());
  return `${ENGINE_READ_FAILED_HEADLINE} ${known ? engineReadFailedDated(lastRunAt) : ENGINE_READ_FAILED_UNDATED}`;
}

export function EngineReadFailedBanner({ dealId }: { dealId: string }) {
  const { failed, lastRunAt } = useEngineReadFailure(dealId);
  const [retrying, setRetrying] = useState(false);
  if (!failed) return null;

  const onRetry = async () => {
    if (retrying) return;
    setRetrying(true);
    try {
      await refreshEngineOutputs(dealId);
    } finally {
      setRetrying(false);
    }
  };

  return (
    <Card className="p-4 mb-5 border-warn-500/40 bg-warn-50" role="alert" data-testid="engine-read-failed-banner">
      <div className="flex items-center gap-3">
        <AlertTriangle size={18} className="text-warn-700 flex-shrink-0" aria-hidden="true" />
        <div className="flex-1 min-w-0 text-[13.5px] font-semibold text-warn-700" data-testid="engine-read-failed-text">
          {engineReadFailedText(lastRunAt)}
        </div>
        <button
          type="button"
          onClick={() => { void onRetry(); }}
          disabled={retrying}
          aria-busy={retrying}
          data-testid="engine-read-failed-retry"
          className="inline-flex items-center gap-1.5 rounded-md bg-warn-700 px-3 py-1.5 text-[12px] font-medium text-white hover:bg-warn-600 disabled:opacity-60 flex-shrink-0"
        >
          {retrying ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
          {retrying ? 'Retrying…' : 'Retry'}
        </button>
      </div>
    </Card>
  );
}
