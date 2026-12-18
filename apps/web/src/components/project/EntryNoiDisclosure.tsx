import { entryNoiDisclosureLines } from '@/lib/purchasePrice';
import { getEngineField, useEngineOutputs } from '@/lib/hooks/useEngineOutputs';
import { palette } from '@/components/design';

type Outputs = ReturnType<typeof useEngineOutputs>['outputs'];

/**
 * FON-130 (Sam, 2026-12-17) — why the Entry NOI is not the T-12's NOI: the
 * management-fee basis beside the T-12's own fee, the occupancy and ADR the
 * entry year ran at, and where the T-12's own lines do not foot to its stated
 * NOI. The engine writes the sentences; this prints them verbatim (the workbook,
 * the PDF and the deck print the same ones). Nothing on a run without them.
 */
export default function EntryNoiDisclosure({ outputs, style }: { outputs: Outputs; style?: React.CSSProperties }) {
  const lines = entryNoiDisclosureLines({
    basisStamp: getEngineField<string>(outputs, 'expense', 'run_rate_noi_basis'),
    entryNoi: getEngineField<number>(outputs, 'expense', 'run_rate_noi_at_entry'),
    entrySentences: getEngineField<unknown>(outputs, 'expense', 'entry_noi_disclosures'),
    t12Sentence: getEngineField<unknown>(outputs, 'expense', 't12_noi_disclosure'),
    t12Noi: getEngineField<number>(outputs, 'expense', 't12_ebitda'),
  });
  if (!lines.length) return null;
  return (
    <div data-testid="entry-noi-disclosure" style={{ fontSize: 11.5, lineHeight: 1.55, color: palette.textSecondary, ...style }}>
      {lines.map((l) => (
        <div key={l.label}>
          <strong style={{ fontWeight: 600, color: palette.ink }}>{l.label}.</strong> {l.text}
        </div>
      ))}
    </div>
  );
}
