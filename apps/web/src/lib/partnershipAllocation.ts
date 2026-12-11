/**
 * Partnership tab — "Allocation of Projected Proceeds" rows (FON-66).
 *
 * Sam (9-14): the allocation preview listed only the tiers that received
 * dollars (Return of Capital / Preferred / one promote band), so a stack whose
 * promote never climbed looked like it had no higher tiers at all. The engine
 * still reports only the rows that carry cash (its output on the Kimpton
 * golden is byte-identical), so the tab merges the configured promote stack
 * in here: every tier the analyst configured is listed, in stack order, and a
 * tier the waterfall never reached shows $0 with a "not reached" caption.
 *
 * Pure functions, so they are unit-tested without rendering the tab.
 */

export type AllocationKind = 'return_of_capital' | 'preferred' | 'catch_up' | 'promote';

/** One row of the dollar waterfall as the worker reports it. */
export interface TierAllocationRow {
  label: string;
  kind: AllocationKind;
  gp_amount: number;
  lp_amount: number;
  total_amount: number;
}

/** One promote band as the tab resolves it (analyst override, else the
 *  term the deal carries); undefined when the analyst has not set it yet. */
export interface ConfiguredTier {
  hurdle: number | undefined;
  gp: number | undefined;
}

export type AllocationRowStatus =
  /** The engine reported dollars through this row. */
  | 'reached'
  /** A complete, configured band the waterfall never climbed to — $0. */
  | 'not_reached'
  /** A half-entered band the engine omits (no hurdle or no split) — no amounts. */
  | 'incomplete';

export interface AllocationPreviewRow extends TierAllocationRow {
  status: AllocationRowStatus;
  /**
   * FON-66 (Sam's QA, 2026-11-23) — what the preview SHOWS for the row: the
   * same name the Promote Waterfall tier table gives the band ("Promote — to
   * 12% LP IRR", "Tier II — Preferred Return"). `label` stays the engine's
   * positional key ("Tier 1 (to 12%)") so rows still match `tier_allocations`;
   * it is never displayed for a band the configured stack accounts for. An
   * engine promote row no configured band names keeps its engine label — the
   * only name there is for it.
   */
  displayLabel: string;
}

/**
 * The tier table's names for the engine's structural rows (return of capital,
 * preferred return, GP catch-up). One source for both tables so the
 * allocation preview and the Promote Waterfall never disagree.
 */
export const STRUCTURAL_TIER_NAME: Readonly<Record<Exclude<AllocationKind, 'promote'>, string>> = {
  return_of_capital: 'Tier I — Return of Capital',
  preferred: 'Tier II — Preferred Return',
  catch_up: 'Tier III — GP Catch-Up',
};

function structuralDisplayLabel(row: TierAllocationRow): string {
  return row.kind === 'promote' ? row.label : (STRUCTURAL_TIER_NAME[row.kind] ?? row.label);
}

/**
 * Format a fraction as the worker's ``f"{x:.0%}"`` does: ``x × 100`` rounded
 * to an integer, ties to even (Python's float formatting), so the label built
 * here matches the label the engine keys its rows by.
 */
export function pct0(fraction: number): string {
  const x = fraction * 100;
  const floor = Math.floor(x);
  const diff = x - floor;
  let n: number;
  if (diff === 0.5) n = floor % 2 === 0 ? floor : floor + 1;
  else n = Math.round(x);
  return `${n}%`;
}

/**
 * Mirror of the worker's ``promote_tier_label`` (apps/worker/app/engines/
 * partnership.py): the first tier with no GP share is the preferred band
 * ("Preferred (to 10%)"); the top tier of a multi-tier stack is open-ended
 * above the previous hurdle ("Tier 6 (>30%)"); every other tier runs to its
 * hurdle ("Tier 2 (to 15%)").
 */
export function promoteTierLabel(
  position: number,
  hurdle: number,
  gpSplit: number,
  prevHurdle: number | undefined,
  isTop: boolean,
): string {
  if (position === 0 && gpSplit === 0) return `Preferred (to ${pct0(hurdle)})`;
  if (isTop && prevHurdle != null) return `Tier ${position + 1} (>${pct0(prevHurdle)})`;
  return `Tier ${position + 1} (to ${pct0(hurdle)})`;
}

/**
 * FON-66 (Sam, 2026-11-16) — the Promote Waterfall row NAME, on the same
 * semantics as the worker's tier label (``promoteTierLabel``): a band is paid
 * only until the cumulative LP IRR reaches its hurdle ("to 12% LP IRR"), and
 * the top band of a multi-tier stack is open-ended above the PREVIOUS hurdle
 * ("above 12% LP IRR") — its own entered hurdle is not a cap in the engine.
 * The hurdle cell beside the name reads ``promoteTierHurdleCell`` ("Until 12%
 * LP IRR"), so for every capped band the two carry the same number. The old
 * name said "above <own hurdle>" for the top band, which contradicted the
 * hurdle cell on a one-tier stack ("above 12%" next to "Until 12%").
 */
export function promoteTierName(
  position: number,
  hurdle: number,
  prevHurdle: number | undefined,
  isTop: boolean,
): string {
  if (isTop && position > 0 && prevHurdle != null) return `Promote — above ${pct0(prevHurdle)} LP IRR`;
  return `Promote — to ${pct0(hurdle)} LP IRR`;
}

/**
 * The hurdle cell of a promote band — the entered hurdle, as the engine
 * applies it: the band's split runs until the LP IRR reaches it.
 *
 * QA round 6 (Sam, 2026-12-11, deal 8ca17093): on a ONE-tier stack the cell
 * read "Until 12% LP IRR" while the tier took every residual dollar — the
 * engine's top tier takes whatever is left whether or not the LP IRR passes
 * the hurdle, and with no tier above it there is nothing to step up to. The
 * configured hurdle stays visible (it is the analyst's term and the worker's
 * tier label still carries it, "Tier 1 (to 12%)"), and the cell says it has
 * no effect. The name beside it (`promoteTierName`, "Promote — to 12% LP IRR")
 * is unchanged, so the two still carry the same number.
 */
export function promoteTierHurdleCell(hurdle: number, singleTier = false): string {
  if (singleTier) return `${pct0(hurdle)} LP IRR · no step-up — a single tier takes all residual`;
  return `Until ${pct0(hurdle)} LP IRR`;
}

const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/**
 * The name the Promote Waterfall tier table shows for the configured band at
 * `pos` (0-based, over the VISIBLE stack in order — incomplete bands count,
 * as the table numbers them): a half-entered band reads "Promote — tier N ·
 * incomplete"; otherwise `promoteTierName` over the band's hurdle, the
 * preceding visible band's hurdle (when it has one) and whether this is the
 * top row. The tier table and the allocation preview both read this, so the
 * two tables name a band identically.
 */
export function promoteRowName(tiers: readonly ConfiguredTier[], pos: number): string {
  const t = tiers[pos];
  if (t == null || !isNum(t.hurdle) || !isNum(t.gp)) return `Promote — tier ${pos + 1} · incomplete`;
  const prev = pos > 0 ? tiers[pos - 1]?.hurdle : undefined;
  return promoteTierName(pos, t.hurdle, isNum(prev) ? prev : undefined, pos === tiers.length - 1);
}

/**
 * The preview rows: the engine's structural rows (return of capital,
 * preferred, catch-up) in the order it emitted them, then one row per
 * configured promote band in stack order — the engine's row when it carries
 * dollars, a $0 "not reached" row when it does not, a no-amount "incomplete"
 * row for a half-entered band — and finally any engine promote row that no
 * configured band accounts for (an older run, or a stack edited since), so no
 * distributed dollar is ever dropped from the table.
 *
 * With no configured bands (or no engine rows at all) the engine's rows are
 * returned as they are.
 */
export function allocationPreviewRows(
  allocations: readonly TierAllocationRow[] | undefined,
  configured: readonly ConfiguredTier[],
): AllocationPreviewRow[] {
  const engineRows: AllocationPreviewRow[] = (allocations ?? []).map((a) => ({
    ...a,
    status: 'reached',
    displayLabel: structuralDisplayLabel(a),
  }));
  if (engineRows.length === 0 || configured.length === 0) return engineRows;

  // The packed stack the worker builds: complete bands only, in stack order,
  // labelled positionally exactly as the engine labels them.
  const complete = configured
    .map((t, i) => ({ t, i }))
    .filter(({ t }) => isNum(t.hurdle) && isNum(t.gp));
  const labelByIndex = new Map<number, string>();
  complete.forEach(({ t, i }, pos) => {
    const prev = pos > 0 ? complete[pos - 1].t.hurdle : undefined;
    labelByIndex.set(
      i,
      promoteTierLabel(pos, t.hurdle as number, t.gp as number, prev, pos === complete.length - 1),
    );
  });

  const structural = engineRows.filter((r) => r.kind !== 'promote');
  const promoteRows = engineRows.filter((r) => r.kind === 'promote');
  const used = new Set<number>();
  const merged: AllocationPreviewRow[] = [];
  configured.forEach((t, i) => {
    // Shown under the tier table's name for the band; matched on the engine's.
    const displayLabel = promoteRowName(configured, i);
    const label = labelByIndex.get(i);
    if (label == null) {
      merged.push({
        label: `Tier ${i + 1} · incomplete`,
        displayLabel,
        kind: 'promote',
        gp_amount: 0,
        lp_amount: 0,
        total_amount: 0,
        status: 'incomplete',
      });
      return;
    }
    const at = promoteRows.findIndex((r, k) => !used.has(k) && r.label === label);
    if (at >= 0) {
      used.add(at);
      merged.push({ ...promoteRows[at], displayLabel });
    } else {
      merged.push({
        label, displayLabel, kind: 'promote', gp_amount: 0, lp_amount: 0, total_amount: 0, status: 'not_reached',
      });
    }
  });
  const leftovers = promoteRows.filter((_, k) => !used.has(k));
  return [...structural, ...merged, ...leftovers];
}
