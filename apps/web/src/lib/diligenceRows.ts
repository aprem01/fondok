/**
 * The IC Memo tab's "Diligence & open items" rows — one pure rule set.
 *
 * The tab turns the worker's consolidated variance flags into diligence
 * items: severity first, then the larger absolute variance, the top six,
 * each with a title ("Total revenue — broker overstates the actual by
 * 15.3%"), a body ("Total revenue: broker materials report $15.9M against
 * $13.8M in <statement>."), an impact line ("Estimated NOI impact $1.0M ·
 * broker figure taken at face vs. the actual" / "Revenue-line variance —
 * NOI impact not estimated"), the Technical-detail text and the analyst's
 * persisted status (`memo_diligence[concept]`).
 *
 * The memo PDF prints the SAME rows from a Python port
 * (`apps/worker/app/export/diligence_rows.py`). QA round 6 review: the PDF
 * had re-implemented this rule over fields the payload did not carry and
 * printed different lines than the tab (a percent flag as "$0 against $0", a
 * basis mismatch as "Critical · overstates by 900.0%"). Keeping the rule here
 * — and nowhere else on the web — is what lets
 * `__tests__/diligenceRowsParity.test.ts` pin the two implementations to one
 * fixture byte for byte. Every string below comes from the flag or the
 * status map; nothing is invented.
 */
import { fmtCurrency, fmtPct } from '@/lib/format';
import type { VarianceFlag } from '@/lib/variance';

export type DiligenceSeverity = 'Critical' | 'Minor';
export type DiligenceStatus = 'Open' | 'Resolved' | 'Accepted';

/** `memo_diligence` as the tab holds it: concept → status (+ optional note). */
export type DiligenceStatusMap = Record<string, { status: DiligenceStatus; note?: string }>;

export interface DiligenceRow {
  /** Concept key — the persisted `memo_diligence` key, stable across reloads. */
  id: string;
  severity: DiligenceSeverity;
  /** "{Concept} — broker overstates the actual by {pct}" (or understates / market / mismatch). */
  title: string;
  /** Business-readable detail, numbers from the flag itself. */
  body: string;
  /** A dollar figure ONLY for an NOI-basis flag; otherwise says why not. */
  impact: string;
  /** Technical detail: concept, raw paths + rule ids, sources, excluded rows. */
  raw: string;
  status: DiligenceStatus;
  note: string | null;
  /** The title as the tab prints it — suffixed "— resolved" / "— variance accepted" when not Open. */
  headline: string;
}

const SEVERITY_RANK: Record<string, number> = { CRITICAL: 2, WARN: 1, INFO: 0 };

export const DILIGENCE_LIMIT = 6;

/**
 * The tab's rows, in the tab's order. `limit` is the slice the tab shows
 * (six). Rows a reader never sees are not built.
 */
export function buildDiligenceRows(
  flags: readonly VarianceFlag[],
  status: DiligenceStatusMap,
  limit: number = DILIGENCE_LIMIT,
): DiligenceRow[] {
  return [...flags]
    .sort(
      (a, b) =>
        (SEVERITY_RANK[b.severity] ?? 0) - (SEVERITY_RANK[a.severity] ?? 0) ||
        Math.abs(b.variance_abs ?? 0) - Math.abs(a.variance_abs ?? 0),
    )
    .slice(0, limit)
    .map((f) => {
      const critical = f.severity === 'CRITICAL';
      const id = f.concept ?? f.metric;
      const label = f.field_label || 'Broker vs actual';
      const basis = f.impact_basis ?? 'other';
      const isPercent = f.format === 'percent';
      const isMarket = /_vs_market$/.test(id);
      const fmtV = (v: number) => (isPercent ? fmtPct(v, 1) : fmtCurrency(v, { compact: true }));
      // Review pass 18: a percent row's gap is in POINTS — the absolute
      // difference (|broker − actual| × 100), never the relative change
      // (gop_margin 42% vs 38% is 4.0 pts, not 10.5). For a ratio concept
      // (occupancy) the worker's delta_pct already IS the absolute gap.
      const ptsBase = f.variance_abs ?? f.variance_pct;
      const pctText = isPercent
        ? ptsBase != null
          ? `${(Math.abs(ptsBase) * 100).toFixed(1)} pts`
          : null
        : f.variance_pct != null
          ? fmtPct(Math.abs(f.variance_pct), 1)
          : null;

      // FON-54a plausibility guard: the two figures are not on the same
      // basis (a percent vs a fraction, a month vs a year) — say so, never
      // dress it up as a variance with a severity.
      const mismatch = f.basis_mismatch === true;

      // FON-22 — the actual is named by its statement (the one the model
      // uses), never an assumed "T-12"; a derived actual says how.
      const actualIn = f.actual_source ?? 'the actuals statement';
      const derivedNote = f.actual_basis ? ` (${f.actual_basis})` : '';

      // Review pass 2 (F12): with no broker figure or no actual there is no
      // direction to state — `broker_overstates` would read (0 > 0) = false
      // and print "understates", which nothing in the data supports. The
      // title is the label alone; the body carries the flag's own explanation.
      const noFigures = f.broker_value == null || f.t12_value == null;

      const title = mismatch
        ? `${label} — basis mismatch, needs review`
        : isMarket
          ? `${label} — broker projects ${pctText ? `${pctText} ` : ''}${f.broker_overstates ? 'above' : 'below'} the market forecast`
          : noFigures
            ? label
            : `${label} — broker ${f.broker_overstates ? 'overstates' : 'understates'} the actual${pctText ? ` by ${pctText}` : ''}`;

      const body =
        mismatch || isMarket || f.broker_value == null || f.t12_value == null
          ? f.explanation
          : `${label}: broker materials report ${fmtV(f.broker_value)} against ${fmtV(f.t12_value)}${derivedNote} in ${actualIn}.`;

      const impact = mismatch
        ? 'Basis mismatch — the broker and actual figures are not on the same basis; no variance severity assigned'
        : basis === 'noi' && Math.abs(f.noi_impact_usd) > 0
          ? `Estimated NOI impact ${fmtCurrency(Math.abs(f.noi_impact_usd), { compact: true })} · broker figure taken at face vs. the actual`
          : basis === 'revenue'
            ? 'Revenue-line variance — NOI impact not estimated'
            : basis === 'expense'
              ? 'Expense-line variance — NOI impact not estimated'
              : isMarket
                ? 'Market-forecast variance — NOI impact not estimated'
                : 'NOI impact not estimated';

      // Technical detail: the normalized concept, every raw path + rule id,
      // its source document, any unit conversion, and the rows that were
      // EXCLUDED from the comparison with the reason.
      const fmtRaw = (v: number | null | undefined) =>
        v == null ? '—' : isPercent ? fmtPct(v, 1) : `$${Math.round(v).toLocaleString('en-US')}`;
      const allRows =
        f.raw_fields && f.raw_fields.length > 0
          ? f.raw_fields
          : [
              {
                field: f.metric,
                rule_id: f.rule_id,
                severity: f.severity,
                broker: f.broker_value ?? null,
                actual: f.t12_value ?? null,
                source_page: f.source_documents[0]?.page ?? null,
              },
            ];
      const admitted = allRows.filter((r) => !('excluded_reason' in r && r.excluded_reason));
      const excluded = allRows.filter((r) => 'excluded_reason' in r && r.excluded_reason);
      const src = (r: { source_doc_type?: string | null; source_document?: string | null }) =>
        r.source_doc_type || r.source_document ? ` · source ${[r.source_doc_type, r.source_document].filter(Boolean).join(' ')}` : '';
      const rawLines = admitted.map(
        (r) =>
          `rule ${r.rule_id ?? f.rule_id} · field ${r.field} · broker ${fmtRaw(r.broker)} vs actual ${fmtRaw(r.actual)}${r.source_page ? ` · p.${r.source_page}` : ''}${src(r)}${'unit_note' in r && r.unit_note ? ` · ${r.unit_note}` : ''}${'basis_mismatch' in r && r.basis_mismatch ? ' · basis mismatch' : ''}`,
      );
      const excludedLines = excluded.map(
        (r) => `excluded · field ${r.field}${r.broker != null ? ` · value ${fmtRaw(r.broker)}` : ''}${src(r)} · ${r.excluded_reason}`,
      );
      const raw = [
        `concept ${id} · impact basis ${basis} · ${admitted.length} raw field${admitted.length === 1 ? '' : 's'} consolidated${excluded.length ? ` · ${excluded.length} excluded` : ''}`,
        ...(f.actual_source ? [`actual from ${f.actual_source}${f.actual_basis ? ` · ${f.actual_basis}` : ''}`] : []),
        ...rawLines,
        ...excludedLines,
      ].join('\n');

      const st = status[id];
      const rowStatus: DiligenceStatus = st?.status ?? 'Open';
      const headline =
        rowStatus === 'Open' ? title : rowStatus === 'Accepted' ? `${title} — variance accepted` : `${title} — resolved`;

      return {
        id,
        severity: critical ? 'Critical' : 'Minor',
        title,
        body,
        impact,
        raw,
        status: rowStatus,
        note: st?.note ?? null,
        headline,
      };
    });
}

/** Critical rows the analyst has neither resolved nor accepted. */
export function openCriticalCount(rows: readonly DiligenceRow[]): number {
  return rows.filter((d) => d.severity === 'Critical' && d.status === 'Open').length;
}

/** The card's header line — "6 critical diligence items remain open" / "All critical diligence items resolved". */
export function diligenceSummary(openCritical: number): string {
  return openCritical
    ? `${openCritical} critical diligence item${openCritical === 1 ? ' remains' : 's remain'} open`
    : 'All critical diligence items resolved';
}
