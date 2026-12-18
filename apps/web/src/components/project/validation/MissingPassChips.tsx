'use client';

/**
 * MissingPassChips — FON-77. One persistent chip per post-extraction check
 * that FAILED on a document ("USALI score missing", …), so a document that
 * lost a check no longer looks identical to one where everything landed.
 *
 * Renders nothing for a document with no failed check (which includes every
 * document processed before the worker recorded this). When the host passes
 * ``onReextract`` each chip is the existing "Re-run extraction" action for
 * that document (same confirm step); otherwise the chips are static.
 */

import { AlertTriangle } from 'lucide-react';
import { cn } from '@/lib/format';
import { missingPassLabels } from '@/lib/missingPasses';

const CHIP_CLS =
  'inline-flex items-center gap-1 text-[10.5px] font-medium whitespace-nowrap rounded-full ' +
  'px-2 py-0.5 border border-warn-500/30 bg-warn-50 text-warn-700';

export function MissingPassChips({
  failedPasses,
  docName,
  onReextract,
  reextractDisabledReason = null,
  showHelp = false,
  className,
}: {
  failedPasses: ReadonlyArray<string> | null | undefined;
  docName: string;
  /** Opens the host's re-run confirm for this document. */
  onReextract?: () => void;
  /** Why a re-run cannot be asked for right now (still processing, …). */
  reextractDisabledReason?: string | null;
  /** Also print the help under the chips (detail view): one line per
   *  distinct sentence among the chips shown. In a row it is each chip's
   *  tooltip. */
  showHelp?: boolean;
  className?: string;
}) {
  const missing = missingPassLabels(failedPasses);
  if (missing.length === 0) return null;
  const actionable = !!onReextract && !reextractDisabledReason;
  const helps = [...new Set(missing.map((m) => m.help))];
  return (
    <span
      data-testid="missing-passes"
      className={cn('inline-flex flex-wrap items-center gap-1.5', className)}
    >
      {missing.map((m) =>
        actionable ? (
          <button
            key={m.pass}
            type="button"
            data-testid={`missing-pass-${m.pass}`}
            onClick={onReextract}
            title={m.help}
            aria-label={`${m.label} for ${docName}. ${m.help}`}
            className={cn(
              CHIP_CLS,
              'hover:border-warn-500/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500',
            )}
          >
            <AlertTriangle size={11} aria-hidden="true" />
            {m.label}
          </button>
        ) : (
          <span
            key={m.pass}
            data-testid={`missing-pass-${m.pass}`}
            title={m.help}
            className={CHIP_CLS}
          >
            <AlertTriangle size={11} aria-hidden="true" />
            {m.label}
          </span>
        ),
      )}
      {showHelp &&
        helps.map((help) => (
          <span
            key={help}
            data-testid="missing-passes-help"
            className="basis-full text-[11.5px] text-ink-500"
          >
            {help}
          </span>
        ))}
    </span>
  );
}
