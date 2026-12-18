'use client';
import {
  useState,
  useEffect,
  useRef,
  useCallback,
  useMemo,
  type ReactNode,
} from 'react';
import { useParams } from 'next/navigation';
import { Handshake, Plus, Trash2 } from 'lucide-react';
import { useSubTab } from '@/lib/hooks/useSubTab';
import { api, isWorkerConnected, userMessage, type ValueState } from '@/lib/api';
import { useEngineRun } from '@/lib/hooks/useEngineRun';
import { useDeal } from '@/lib/hooks/useDeal';
import { useToast } from '@/components/ui/Toast';
import { Card } from '@/components/ui/Card';
import { getEngineField, hasEngineFigures, useEngineOutputs, refreshEngineOutputs } from '@/lib/hooks/useEngineOutputs';
import { useTraceGraph } from '@/lib/hooks/useValueTrace';
import { useSourceLookup, type ResolvedSource } from '@/lib/hooks/useDealProvenance';
import EngineHeader from './EngineHeader';
import { EngineOutputsError } from './EngineOutputsError';
import EngineRightRail from './EngineRightRail';
import EngineRunHistory from './EngineRunHistory';
import WhatJustHappened from './WhatJustHappened';
import { IntroCard } from '@/components/help/IntroCard';
import { fmtCurrency, fmtPct, cn } from '@/lib/format';
import { partnershipIrrTimingNote, type WaterfallPeriod } from '@/lib/partnershipTiming';
import {
  allocationPreviewRows,
  promoteRowName,
  promoteTierHurdleCell,
  STRUCTURAL_TIER_NAME,
  type AllocationPreviewRow,
  type ConfiguredTier,
} from '@/lib/partnershipAllocation';
import {
  SectionCard,
  SubTabNav,
  StatementTable,
  ProvenanceDot,
  palette,
  prov,
  radius,
  InlineEditControls,
  inlineEditInputStyle,
  useCancelOnOutside,
  NO_OP_EDIT_MESSAGE,
} from '@/components/design';
import { isNoOpEdit } from '@/lib/fieldValue';
import {
  applyOverridePatch,
  patchRequiresNote,
  requiresNote,
  NOTE_REQUIRED_MESSAGE,
} from '@/lib/overrideNote';

// ─── Canonical structure (design/canonical/Partnership Tab.dc.html) ──────────
// Three sub-tabs, exactly as the prototype: Summary · Waterfall · Cash Flows.
// FON-59 #4 — the sub-tab *id* is the URL slug (`?tab=partnership&sub=…`); the
// label is display only.
const SUB_TABS = [
  { id: 'summary', label: 'Summary' },
  { id: 'waterfall', label: 'Waterfall' },
  { id: 'cash-flows', label: 'Cash Flows' },
] as const;
type SubTab = (typeof SUB_TABS)[number]['id'];
const SUB_TAB_IDS = SUB_TABS.map((t) => t.id) as readonly SubTab[];
// FON-66 (R-071) — the Summary caption says what this tab is: the EQUITY
// partnership, i.e. the distribution waterfall between the equity partners
// (LP investors) and the sponsor (GP).
const SUB_CAPTION: Record<SubTab, string> = {
  summary: 'Equity partnership — LP / GP split, preferred return, promote tiers and the distribution waterfall between the equity partners and the sponsor',
  waterfall: 'The partnership assumption workspace',
  'cash-flows': 'Contributions and distributions through exit',
};

/** One plain statement of what the Partnership tab models, reused by the
 *  intro card and the Summary header so the two never drift. */
const EQUITY_PARTNERSHIP_STATEMENT =
  'This is the equity partnership: how every dollar of equity cash flow is split between the equity partners (the LP investors) and the sponsor (the GP) — the LP / GP equity split, the preferred return, the promote tiers and the distribution waterfall that allocates each distribution between them.';

const COMPOUNDING_OPTIONS = [
  'Annual / cumulative',
  'Annual / non-cumulative',
  'Quarterly / cumulative',
];

// C3 (Wave 3) — the web carries no partnership terms of its own, and the
// platform suggests none. The terms the DEAL carries (a partnership document
// or the analyst's overrides) reach this tab through the deal's
// assumption_sources payload as `partnership.*` keys; a term the deal does
// not carry is absent there and renders "—" (awaiting data). Each tier's
// editable fields persist as indexed field_overrides
// (`partnership.waterfall.<idx>.<field>`); `hurdle`/`gp` are fractions, LP
// split derives as `1 - gp`. Index order is load-bearing — the worker keys
// overrides by position.
const PARTNERSHIP_SOURCE = {
  prefRate: 'partnership.pref_rate',
  gpEquityPct: 'partnership.gp_equity_pct',
  tierCount: 'partnership.waterfall.tier_count',
  tier: (i: number, field: 'hurdle_rate' | 'gp_split'): string => `partnership.waterfall.${i}.${field}`,
} as const;
/** One promote band as the deal carries it (assumption_sources); a field it
 *  does not carry is undefined (the row then asks the analyst to set it). */
interface CarriedTier {
  hurdle: number | undefined;
  gp: number | undefined;
}
// FON-66 Part A — the analyst can change the promote-tier COUNT (add/remove
// tiers), not just edit the seed bands. The count persists as a single
// `partnership.waterfall.tier_count` field_override the worker reads. Absent →
// the number of tiers the deal carries (C3). Bounds mirror the worker
// (`_MAX_PARTNERSHIP_TIERS`) so the UI can't request a stack the engine clamps.
const TIER_COUNT_PATH = 'partnership.waterfall.tier_count';
const MAX_TIERS = 12;
// FON-66 follow-up — an analyst can remove ANY promote tier (mid-stack, not
// just the top). A removed index persists as a per-index TOMBSTONE override
// (`partnership.waterfall.<idx>.removed = true`) that the worker's builder
// skips, packing the survivors contiguously. `tier_count` stays the upper
// bound of the index space; the UI renders only the non-tombstoned indices
// below it, numbered contiguously to match the built stack. `removed` is
// deliberately not one of the numeric tier fields, so the worker can never
// read it as a hurdle or split.
const tierRemovedPath = (i: number): string => `partnership.waterfall.${i}.removed`;

// Worker partnership PartnerReturn shape (runtime nested `gp`/`lp` objects).
interface PartnerReturn {
  partner: string;
  contributed_equity: number;
  distributions: number;
  irr: number;
  equity_multiple: number;
}

// FON-72 — one row of the dollar waterfall ("Allocation of Projected Proceeds").
interface TierAllocation {
  label: string;
  kind: 'return_of_capital' | 'preferred' | 'catch_up' | 'promote';
  gp_amount: number;
  lp_amount: number;
  total_amount: number;
}

const has = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
const money = (v: number | undefined): string => (has(v) ? fmtCurrency(v) : '—');

/**
 * QA round 6 (Sam, 2026-12-11, deal 8ca17093) — what is INSIDE the "Promote /
 * carry earned" figure. The engine's `promote_amount` is the promote the GP
 * takes off the top of every tier PLUS the full GP catch-up (partnership.py,
 * FON-146 pari passu: promote = Σ tier cash × tier GP promote + catch-up; the
 * GP co-invest's pro rata share of a tier is NOT in it), and
 * `catch_up_amount` is the catch-up alone — so $2,796,301 already includes the
 * $1,755,877 catch-up, and the old note read as if the two were additive.
 * Printed under the figure whenever the run has a catch-up: the catch-up, and
 * the promote above it (promote − catch-up) when both are numbers and the
 * difference is not negative (a negative would be a payload fault, not a
 * figure to print). Null without a catch-up — nothing to explain.
 */
export function promoteCompositionNote(promote: number | undefined, catchUp: number | undefined): string | null {
  if (!has(catchUp) || catchUp <= 0) return null;
  const first = `Includes the ${money(catchUp)} GP catch-up`;
  if (!has(promote) || promote - catchUp < 0) return first;
  return `${first}; ${money(promote - catchUp)} is the promote above it`;
}
const moneyC = (v: number | undefined): string =>
  has(v) ? fmtCurrency(v, { compact: true }) : '—';
const pctv = (v: number | undefined, d = 1): string => (has(v) ? fmtPct(v, d) : '—');

/**
 * QA round 5 (Sam, 2026-12-07, deal b67bfdee) — the Additional Contributions
 * note on a deal whose Partnership engine was Skipped (no terms). The legacy
 * sentence told the analyst to "re-run the Partnership engine"; there is
 * nothing to re-run until terms exist, so the note says what unlocks the row.
 */
/** Review 4 (nit E) — the empty-state sentence when the worker marked the
 *  engine `not_applicable` but sent no payload to quote: say only what the
 *  status says. */
export const PARTNERSHIP_SKIPPED_GENERIC =
  'This run published no partnership split. Enter the partnership terms on the Waterfall sub-tab and run the model to report one.';

/** QA round 5 (review 3, nit F) — the Total invested equity dash beneath a
 *  known Initial equity on a Skipped engine. The total is initial equity plus
 *  the deficit-period calls, and those are the engine's to report: the dash is
 *  "not yet struck", never a zero (the deal cash flow shows deficit periods). */
export const TOTAL_INVESTED_EQUITY_AWAITING_TERMS =
  'Initial equity is known; the later capital calls it adds to are reported once partnership terms are entered — the total is not yet struck (the dash is not a zero).';

export const ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS =
  'Deficit-period capital calls (funded pro-rata GP/LP; the preferred return accrues on them) are reported once partnership terms are entered and the engine runs.';
/** Post-deploy walk of 6614c498 (Sam QA round 5, finding 4) — on a Skipped
 *  engine the two empty tables still said "Run the Partnership engine to
 *  populate …", which is the same misleading advice the Additional
 *  Contributions note dropped: the engine was skipped because the deal has
 *  no partnership terms, so running it changes nothing. Both say what will
 *  make the figures appear instead. */
export const PARTNER_CASH_FLOWS_AWAITING_TERMS =
  'Partner cash flows are reported once partnership terms are entered and the engine runs.';
export const ALLOCATION_PREVIEW_AWAITING_TERMS =
  'The allocation of projected proceeds is reported once partnership terms are entered and the engine runs.';
/** Card header notes over those two empty states — the defaults ("Calculated
 *  from the tiers above …", "By hold year · close through disposition in
 *  year —") assert a calculation that did not happen. */
export const ALLOCATION_PREVIEW_AWAITING_TERMS_NOTE = 'Reported once partnership terms are entered';
export const PARTNER_CASH_FLOWS_AWAITING_TERMS_NOTE = 'By hold year · reported once partnership terms are entered';
export const DISTRIBUTIONS_AWAITING_TERMS_NOTE = 'Reported once partnership terms are entered and the engine runs.';
export const DISTRIBUTIONS_RECONCILE_NOTE = 'GP and LP distributions reconcile to the deal cash flow above.';
/** Summary partner cards when the split is unknown — no dash inside prose
 *  ("— of the equity"), no promote claimed before a waterfall ran. */
export const LP_SHARE_AWAITING_TERMS_NOTE = 'LP share of the equity is reported once partnership terms are entered.';
/** A Skipped engine whose deal already carries a split: the share is known
 *  (the metric above prints it), only the pref / promote are not. */
export const lpShareKnownAwaitingWaterfall = (pct: string): string => `${pct} of the equity · pref and promote are reported once the waterfall runs.`;
export const gpShareKnownAwaitingWaterfall = (pct: string): string => `Co-invest of ${pct} · promote is reported once the waterfall runs.`;
export const PARTNER_RETURNS_NOTE = 'Deal-level economics, then what each partner receives after the waterfall';
export const PARTNER_RETURNS_AWAITING_TERMS_NOTE = 'Deal-level economics · partner returns are reported once partnership terms are entered';
/** The engine row is queued or running: nothing about the waterfall is known
 *  yet. (Failed → *_RUN_FAILED; no row yet → no note at all.) */
export const PARTNER_RETURNS_AWAITING_RUN_NOTE = 'Deal-level economics · partner returns are reported once the Partnership engine completes';
/** Empty-table body while the engine is queued / running — "run the engine" would be wrong advice. */
export const EMPTY_TABLE_AWAITING_RUN = 'Reported once the Partnership engine completes.';
/** A failed row is terminal — "once it completes" never comes; name the action. */
export const EMPTY_TABLE_RUN_FAILED = 'The last Partnership run failed — re-run the Partnership engine.';
export const EMPTY_TABLE_LOADING = 'Loading the Partnership run…';
/** FON-132 — points at the Retry on screen (the page's failed-read banner, or
 *  this tab's read-failure card when nothing has loaded yet), not a page reload. */
export const EMPTY_TABLE_READ_FAILED = 'The Partnership run could not be read. Use Retry above.';
export const PARTNER_RETURNS_RUN_FAILED_NOTE = 'Deal-level economics · the last Partnership run failed — re-run the engine for partner returns';
export const lpShareRunFailed = (pct: string | undefined): string =>
  pct ? `${pct} of the equity · the last Partnership run failed — re-run the engine for pref and promote.` : 'The last Partnership run failed — re-run the engine for the LP share, pref and promote.';
export const gpShareRunFailed = (pct: string | undefined): string =>
  pct ? `Co-invest of ${pct} · the last Partnership run failed — re-run the engine for the promote.` : 'The last Partnership run failed — re-run the engine for the GP co-invest and promote.';
/** Additional Contributions note while the engine is queued / running. */
export const ADDITIONAL_CONTRIBUTIONS_AWAITING_RUN = 'Deficit-period capital calls are reported once the Partnership engine completes.';
/** Additional Contributions note after a failed run (terminal — names the action). */
export const ADDITIONAL_CONTRIBUTIONS_RUN_FAILED = 'The last Partnership run failed — re-run the Partnership engine to report deficit-period capital calls.';
export const ADDITIONAL_CONTRIBUTIONS_LEGACY_RUN =
  'This run predates additional-contribution tracking — re-run the Partnership engine to report deficit-period capital calls (funded pro-rata GP/LP; the preferred return accrues on them).';
export const lpShareAwaitingRun = (pct: string | undefined): string =>
  pct ? `${pct} of the equity · pref and promote are reported once the Partnership engine completes.` : 'LP share of the equity is reported once the Partnership engine completes.';
export const gpShareAwaitingRun = (pct: string | undefined): string =>
  pct ? `Co-invest of ${pct} · promote is reported once the Partnership engine completes.` : 'GP co-invest and promote are reported once the Partnership engine completes.';
export const GP_SHARE_AWAITING_TERMS_NOTE = 'GP co-invest and promote are reported once partnership terms are entered and the waterfall runs.';
/** A complete run that published no ownership split — terms exist and the
 *  waterfall ran, so "enter terms" would be the wrong advice. */
export const LP_SHARE_NOT_PUBLISHED_NOTE = 'LP share of the equity was not published by this run · receives pref before any promote is paid.';
export const GP_SHARE_NOT_PUBLISHED_NOTE = 'GP co-invest share was not published by this run — re-run the Partnership engine to name it.';
const multv = (v: number | undefined): string => (has(v) ? `${v.toFixed(2)}x` : '—');
/** ONE test for "the partner cash-flow schedule can be drawn": the table body,
 *  its card header and the Distributions footer all read this. */
export const partnerFlowsAreUsable = (gpFlows: number[] | undefined, lpFlows: number[] | undefined): boolean =>
  Array.isArray(gpFlows) && Array.isArray(lpFlows) && gpFlows.length > 0 && gpFlows.length === lpFlows.length;
/**
 * FON-131 — the engine's GROSS partner streams by deal year: what each partner
 * paid in (deficit draws and capital calls) and what the waterfall paid out,
 * kept apart. The net streams (`gp_cash_flows` / `lp_cash_flows`) show a year
 * holding both a distribution and a call as one smaller number.
 */
export interface PartnerGrossStreams {
  gpIn: number[];
  lpIn: number[];
  gpOut: number[];
  lpOut: number[];
}
/**
 * The gross streams when the run published all four, each a finite number per
 * row of the net schedule on screen; otherwise `undefined` and every reader
 * falls back to the net streams exactly as before (a run from before FON-131
 * has no gross streams, and none are derived for it).
 */
export function partnerGrossStreams(
  rows: number,
  gpIn: unknown, lpIn: unknown, gpOut: unknown, lpOut: unknown,
): PartnerGrossStreams | undefined {
  const ok = (v: unknown): v is number[] =>
    Array.isArray(v) && v.length === rows && v.every((x) => has(x) && x >= 0);
  if (rows <= 0 || !ok(gpIn) || !ok(lpIn) || !ok(gpOut) || !ok(lpOut)) return undefined;
  return { gpIn, lpIn, gpOut, lpOut };
}
/** Under the Partner Cash Flows table on a complete run that predates the
 *  gross streams: the columns are the net figures, and the notice says so. */
export const PARTNER_CASH_FLOWS_NET_ONLY_NOTE =
  'This run was saved before contributions and distributions were reported separately by year. A year with both a distribution and a capital call shows the net amount, so the distribution columns may not add up to the Total row. Re-run the model to see both.';
/**
 * FON-141 — the deal-level MOIC on this tab is the partnership engine's
 * `deal_equity_multiple`: total distributions over total contributions, the
 * two totals printed on this same tab. The sub-line states that basis, and
 * when the Returns equity multiple (shown on Overview, Returns, Cash Flow and
 * the IC Memo) prints a different figure it says why the two differ.
 */
export const DEAL_MOIC_BASIS_NOTE =
  'Total distributions divided by total contributions, the two totals on this tab.';
export function dealMoicBasisNote(partnershipMoic: number | undefined, returnsMoic: number | undefined): string | null {
  if (!has(partnershipMoic)) return null;
  if (!has(returnsMoic) || multv(returnsMoic) === multv(partnershipMoic)) return DEAL_MOIC_BASIS_NOTE;
  return `${DEAL_MOIC_BASIS_NOTE} The Equity Multiple on Returns is ${multv(returnsMoic)}. It is struck on the deal's cash flow to equity before the partnership split, so it can differ when the hold has capital calls.`;
}
/**
 * Under "Initial Equity Required". The close draw is the equity line in
 * CAPEX > Sources & Uses on most deals. When the run drew less at close than
 * the deal's equity (capital deferred past the close, or a draw schedule) the
 * note prints the Sources & Uses figure and says the rest comes later, so the
 * row never claims to be a line it does not match.
 */
export const INITIAL_EQUITY_IS_SOURCES_AND_USES = 'Drawn at close. This is the equity line in CAPEX › Sources & Uses';
export function initialEquityNote(initialEquity: number | undefined, capitalEquity: number | undefined): string {
  if (!has(initialEquity) || !has(capitalEquity) || Math.abs(initialEquity - capitalEquity) < 1) {
    return INITIAL_EQUITY_IS_SOURCES_AND_USES;
  }
  const line = `Drawn at close. The equity line in CAPEX › Sources & Uses is ${money(capitalEquity)}.`;
  return initialEquity < capitalEquity
    ? `${line} The rest is drawn after close. A later draw is counted on this tab only in a month when the property's cash does not cover it.`
    : line;
}
const sumAll = (flows: number[]): number => flows.reduce((acc, v) => acc + v, 0);
/** Distributions only — a negative entry in the same stream is a capital
 *  call (see PartnerCashFlows), which `gp.distributions` never nets. The
 *  worker nets a call against the same month's take before rolling up, so a
 *  year with both prints net: this check is conservative on such years (the
 *  footer is withheld, never granted wrongly). Only legacy envelopes without
 *  the engine's own `reconciles` flag reach it. */
const sumFlows = (flows: number[] | undefined): number =>
  Array.isArray(flows) ? flows.reduce((acc, v) => acc + (has(v) && v > 0 ? v : 0), 0) : NaN;

function round6(n: number): number {
  return Math.round(n * 1e6) / 1e6;
}

// Read a scalar override, tolerating both the flat scalar and the structured
// `{ value, note }` shape the override panel writes.
function readOverrideNum(
  overrides: Record<string, unknown>,
  path: string,
  fallback: number,
): number {
  const raw = overrides[path];
  const val = raw && typeof raw === 'object' && 'value' in raw
    ? (raw as { value: unknown }).value
    : raw;
  if (val == null || val === '') return fallback;
  const n = typeof val === 'number' ? val : Number(val);
  return Number.isFinite(n) ? n : fallback;
}

// The numeric value the worker published for an assumption_sources key, or
// undefined when the payload does not carry one.
function sourcedNum(source: ResolvedSource | null): number | undefined {
  const v = source?.value;
  if (typeof v === 'number') return Number.isFinite(v) ? v : undefined;
  if (typeof v === 'string' && v.trim() !== '') {
    const n = Number(v);
    return Number.isFinite(n) ? n : undefined;
  }
  return undefined;
}

// Read a boolean override (the tier tombstone), tolerating the structured
// `{ value }` shape and string/number encodings. Absent or unreadable → false,
// so a tier is never hidden by accident.
function readOverrideFlag(overrides: Record<string, unknown>, path: string): boolean {
  const raw = overrides[path];
  const val = raw && typeof raw === 'object' && 'value' in raw
    ? (raw as { value: unknown }).value
    : raw;
  if (val === true || val === 1) return true;
  if (typeof val === 'string') return ['true', '1', 'yes'].includes(val.trim().toLowerCase());
  return false;
}

export default function PartnershipTab() {
  // `?tab=partnership&sub=<slug>` — one convention, deep-linkable.
  const { sub: tab, setSub: setTab } = useSubTab(SUB_TAB_IDS, 'summary');
  const { toast } = useToast();
  const params = useParams();
  const dealId = (params?.id as string | undefined) ?? '';
  const { outputs, previous, settled: outputsSettled, error: outputsError } = useEngineOutputs(dealId);
  const [computing, setComputing] = useState(false);
  const [runToken, setRunToken] = useState<number | null>(null);

  // Compounding is a display-only workspace control in this release (the
  // prototype models it locally; no backend field consumes it yet).
  const [compounding, setCompounding] = useState(COMPOUNDING_OPTIONS[0]);

  // Single inline-editor cursor (canonical `state.editing`) + its draft string.
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  // FON-74 — the justification for the draft above. Cleared on open and on
  // every exit, so a reason can never outlive the change it explained.
  const [note, setNote] = useState('');
  // The value the open editor started on (a fraction), so Save can tell a real
  // change from a re-save of what was already on screen. Null = not yet set.
  const editStartRef = useRef<number | null>(null);

  // ─── FON-66: editable waterfall assumptions ────────────────────────
  // Live deals (real UUID + worker connected) can edit ownership, preferred
  // return, and the promote bands. Edits PATCH the deal's field_overrides and
  // kick a debounced run-all so GP/LP outputs re-derive. Demo / mock numeric
  // deals stay read-only.
  const isMockId = /^\d+$/.test(dealId);
  const liveMode = isWorkerConnected() && !isMockId;
  const { deal, refresh: refreshDeal } = useDeal(dealId);
  const [overrides, setOverrides] = useState<Record<string, unknown>>({});
  useEffect(() => {
    setOverrides((deal?.field_overrides as Record<string, unknown> | undefined) ?? {});
  }, [deal?.field_overrides]);
  const fullRun = useEngineRun(liveMode ? dealId : '', 'returns', { runMode: 'all' });
  const rerunTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (rerunTimerRef.current) clearTimeout(rerunTimerRef.current);
  }, []);

  // Provenance dots read the real /provenance `state` for a partnership output
  // path, falling back to the value's semantic kind. The partnership engine may
  // ship without a provenance sidecar — the fallback is expected, not an error.
  const partnershipTrace = useTraceGraph('partnership');
  const dotState = useCallback(
    (path: string, fallback: ValueState): ValueState =>
      partnershipTrace.get(path)?.state ?? fallback,
    [partnershipTrace],
  );

  // Persist one or more overrides in a single PATCH. Complementary fields
  // (GP/LP ownership, GP/LP tier split) are saved together so the engine never
  // sees an inconsistent pair. A null value clears that override. Booleans
  // carry the per-tier tombstone (`<idx>.removed`).
  // FON-74 — the analyst's justification rides with every key in the patch, so
  // a complementary pair (GP% + LP%, GP split + LP split) carries one reason on
  // both sides. Refused here as well as by the API so the analyst reads the
  // message rather than a 422.
  const onSaveOverride = useCallback(
    async (patch: Record<string, number | boolean | null>, note = '') => {
      if (!liveMode) {
        toast('Editing is disabled on demo deals', { type: 'info' });
        return;
      }
      if (!note.trim() && patchRequiresNote(patch)) {
        toast(NOTE_REQUIRED_MESSAGE, { type: 'error' });
        return;
      }
      const next = applyOverridePatch(overrides, patch, note);
      setOverrides(next); // optimistic
      try {
        await api.deals.update(dealId, { field_overrides: next });
        toast('Saved — re-running engines', { type: 'success' });
        void refreshDeal?.();
        if (rerunTimerRef.current) clearTimeout(rerunTimerRef.current);
        rerunTimerRef.current = setTimeout(() => {
          void fullRun.run();
        }, 1500);
      } catch (err) {
        setOverrides(overrides); // rollback
        const msg = userMessage(err);
        toast(`Save failed: ${msg}`, { type: 'error' });
      }
    },
    [overrides, dealId, liveMode, toast, refreshDeal, fullRun],
  );

  // Commit the inline editor: `raw` (whole-percent string) → fraction, routed to
  // the given override key(s). Complementary keys derive `1 - fraction`.
  // `force` skips the unchanged-value guard: used while the worker refuses the
  // stored ownership pair, where re-saving the same GP share must still write
  // GP and its complement so the pair adds up again.
  const commitPct = useCallback(
    (primaryKey: string, complementKey?: string, force = false) => {
      const close = () => { editStartRef.current = null; setEditing(null); setDraft(''); setNote(''); };
      const t = draft.trim();
      if (t === '') { close(); return; }
      const p = Number(t.replace(/[^0-9.\-]/g, ''));
      if (!Number.isFinite(p)) { close(); return; }
      const frac = round6(p / 100);
      // FON-63 / FON-66 §1 — the guard runs on the PRIMARY key against the
      // value the editor opened on. An unchanged GP ownership must write
      // NEITHER gp nor lp: deriving the complement off a no-op was minting two
      // phantom overrides per stray Save.
      if (!force && isNoOpEdit(frac, editStartRef.current, 'pct_fraction')) {
        close();
        toast(NO_OP_EDIT_MESSAGE, { type: 'info' });
        return;
      }
      const patch: Record<string, number> = { [primaryKey]: frac };
      if (complementKey) patch[complementKey] = round6(1 - frac);
      // FON-74 — AFTER the no-op guard: re-saving a value unchanged exits
      // quietly, and only a real change is asked to justify itself. The editor
      // stays open so the analyst types the reason instead of losing the edit.
      const justification = note.trim();
      if (!justification && patchRequiresNote(patch)) {
        toast(NOTE_REQUIRED_MESSAGE, { type: 'error' });
        return;
      }
      close();
      void onSaveOverride(patch, justification);
    },
    [draft, note, onSaveOverride, toast],
  );
  // FON-66 (Sam, 2026-11-16) — "Clear override": drop the key(s) from
  // `field_overrides` (a null patch deletes; the API treats a key leaving the
  // blob as a revert to source, so no justification is asked). Complementary
  // pairs (GP% + LP%, GP split + LP split) clear together so the engine never
  // sees half a term. Sam's workaround — clearing the input and saving — only
  // closes the editor (an empty draft is a no-op), which is why 10% stuck.
  const onClearOverride = useCallback(
    (keys: string[]) => {
      editStartRef.current = null; setEditing(null); setDraft(''); setNote('');
      const patch: Record<string, null> = {};
      for (const k of keys) patch[k] = null;
      void onSaveOverride(patch);
    },
    [onSaveOverride],
  );
  const hasOverride = useCallback((key: string) => overrides[key] != null, [overrides]);
  const startEdit = useCallback((id: string, currentFraction: number | null) => {
    editStartRef.current = currentFraction;
    setNote('');
    setEditing(id);
    setDraft(
      currentFraction == null
        ? ''
        : (currentFraction * 100).toFixed(currentFraction * 100 % 1 === 0 ? 0 : 1),
    );
  }, []);
  const cancelEdit = useCallback(() => {
    // Exits edit mode with no network call — Cancel, Esc and click-outside
    // all land here.
    editStartRef.current = null;
    setEditing(null);
    setDraft('');
    setNote('');
  }, []);

  // ─── C3: the partnership terms the deal carries ────────────────────
  const lookupSource = useSourceLookup();
  const carriedTiers = useMemo<CarriedTier[]>(() => {
    const declared = sourcedNum(lookupSource(PARTNERSHIP_SOURCE.tierCount));
    const bound = declared != null ? Math.max(0, Math.min(MAX_TIERS, Math.round(declared))) : MAX_TIERS;
    const tiers: CarriedTier[] = [];
    for (let i = 0; i < bound; i += 1) {
      const hurdle = sourcedNum(lookupSource(PARTNERSHIP_SOURCE.tier(i, 'hurdle_rate')));
      const gp = sourcedNum(lookupSource(PARTNERSHIP_SOURCE.tier(i, 'gp_split')));
      // Without a declared count the ladder is the contiguous run of bands
      // the payload carries.
      if (declared == null && hurdle == null && gp == null) break;
      tiers.push({ hurdle, gp });
    }
    return tiers;
  }, [lookupSource]);
  const carriedPrefRate = sourcedNum(lookupSource(PARTNERSHIP_SOURCE.prefRate));
  const carriedGpPct = sourcedNum(lookupSource(PARTNERSHIP_SOURCE.gpEquityPct));

  // ─── FON-66 Part A: variable promote-tier count ────────────────────
  // How many promote tiers this deal has. An analyst override wins; absent →
  // the number of tiers the deal carries. Clamped to the worker's [1, MAX_TIERS] range so the UI
  // and engine never disagree on the count.
  const tierCount = Math.max(
    1,
    Math.min(
      MAX_TIERS,
      Math.round(readOverrideNum(overrides, TIER_COUNT_PATH, carriedTiers.length)),
    ),
  );
  // FON-66 follow-up — the tiers actually in the stack: every index below the
  // bound that has NOT been tombstoned, in index order. This mirrors the
  // worker builder exactly (skip tombstones, pack the survivors), so the rows
  // the analyst sees are the tiers the engine runs. Floor of one, also
  // mirrored: if every index is tombstoned the worker keeps the lowest one.
  const visibleTierIndices = useMemo(() => {
    const all = Array.from({ length: tierCount }, (_, i) => i);
    const visible = all.filter((i) => !readOverrideFlag(overrides, tierRemovedPath(i)));
    return visible.length > 0 ? visible : all.slice(0, 1);
  }, [overrides, tierCount]);
  // A tier's current hurdle/GP split: analyst override wins, else the worker's
  // reference value; undefined when neither exists (never a stand-in 0).
  const tierHurdleAt = useCallback(
    (i: number): number | undefined => {
      const v = readOverrideNum(overrides, `partnership.waterfall.${i}.hurdle_rate`, carriedTiers[i]?.hurdle ?? NaN);
      return Number.isFinite(v) ? v : undefined;
    },
    [overrides, carriedTiers],
  );
  const tierGpAt = (i: number): number | undefined => {
    const v = readOverrideNum(overrides, `partnership.waterfall.${i}.gp_split`, carriedTiers[i]?.gp ?? NaN);
    return Number.isFinite(v) ? v : undefined;
  };

  // "+ Add tier" — append a promote tier. It starts as a coherent, honest
  // default the analyst must complete: a hurdle one step above the current top
  // tier and a 100% LP / 0% GP split (NO promote is fabricated — the analyst
  // raises the GP split deliberately). Persisted together with the bumped
  // tier_count so the worker sees a complete tier on the next run. The new
  // tier is ALWAYS a fresh index at the bound — a tombstoned hole is never
  // reused, so a removed tier's values can never resurface through +Add.
  const onAddTier = useCallback((note: string) => {
    if (!liveMode) {
      toast('Editing is disabled on demo deals', { type: 'info' });
      return;
    }
    if (tierCount >= MAX_TIERS) {
      toast(`Waterfalls are capped at ${MAX_TIERS} tiers`, { type: 'info' });
      return;
    }
    const newIdx = tierCount; // 0-based index of the appended tier
    const topVisible = visibleTierIndices[visibleTierIndices.length - 1] ?? tierCount - 1;
    const prevHurdle = tierHurdleAt(topVisible);
    // FON-74 — the tier COUNT is the waterfall's shape and needs no reason, but
    // the hurdle and splits it seeds are numbers the engine runs on, so the
    // analyst says why the tier exists. With no known hurdle below it the new
    // tier's hurdle is left for the analyst to set (the row reads "Set hurdle").
    void onSaveOverride({
      [TIER_COUNT_PATH]: tierCount + 1,
      ...(prevHurdle != null
        ? { [`partnership.waterfall.${newIdx}.hurdle_rate`]: round6(Math.min(0.99, prevHurdle + 0.05)) }
        : {}),
      [`partnership.waterfall.${newIdx}.gp_split`]: 0,
      [`partnership.waterfall.${newIdx}.lp_split`]: 1,
    }, note);
  }, [liveMode, tierCount, visibleTierIndices, tierHurdleAt, onSaveOverride, toast]);

  // "Remove" — drop ANY promote tier (FON-66 follow-up). Two persistence
  // shapes, both read by the worker builder:
  //  * Removing the TOP visible tier lowers tier_count to just above the next
  //    surviving tier and clears every override (values AND tombstones) at or
  //    beyond the new bound. With no tombstones present this is exactly the
  //    shipped Part A behaviour (count − 1, clear that index); with trailing
  //    tombstones it compacts them away so the index space stays tight. When
  //    the count returns to the seed length we clear tier_count entirely
  //    (restores the pure default).
  //  * Removing a MID-STACK tier writes the per-index tombstone
  //    (`<idx>.removed = true`) and clears that index's hurdle/split
  //    overrides so no stale value can ever resurface. tier_count and every
  //    other tier's values are untouched — the worker skips the index and
  //    packs the survivors, each keeping its own hurdle and splits.
  // The last surviving tier can't be removed (the waterfall needs one promote
  // tier — the worker enforces the same floor).
  const onRemoveTier = useCallback(
    (idx: number) => {
      if (!liveMode) {
        toast('Editing is disabled on demo deals', { type: 'info' });
        return;
      }
      const visible = visibleTierIndices;
      if (visible.length <= 1 || !visible.includes(idx)) return;
      const patch: Record<string, number | boolean | null> = {};
      const topVisible = visible[visible.length - 1];
      if (idx === topVisible) {
        const newCount = visible[visible.length - 2] + 1; // next survivor + 1
        patch[TIER_COUNT_PATH] = newCount === carriedTiers.length ? null : newCount;
        for (let j = newCount; j < tierCount; j += 1) {
          patch[`partnership.waterfall.${j}.hurdle_rate`] = null;
          patch[`partnership.waterfall.${j}.gp_split`] = null;
          patch[`partnership.waterfall.${j}.lp_split`] = null;
          patch[tierRemovedPath(j)] = null;
        }
      } else {
        patch[tierRemovedPath(idx)] = true;
        patch[`partnership.waterfall.${idx}.hurdle_rate`] = null;
        patch[`partnership.waterfall.${idx}.gp_split`] = null;
        patch[`partnership.waterfall.${idx}.lp_split`] = null;
      }
      void onSaveOverride(patch);
    },
    [liveMode, tierCount, visibleTierIndices, carriedTiers.length, onSaveOverride, toast],
  );
  // Summary-tab helper — which visible tier is the INITIAL promote band.
  //
  // FON-66 (Sam's QA, 2026-11-23, d0bfe816): waterfall[0] IS the first promote
  // band above the pref. The preferred return is the engine's own `pref_rate`
  // step (apps/worker/app/engines/partnership.py — "Tier 1 — preferred return"
  // accrues from `payload.pref_rate`; the promote loop then walks EVERY
  // `payload.waterfall` tier), and the worker builds waterfall[i] straight from
  // `partnership.waterfall.<i>.{hurdle_rate, gp_split}` (engine_runner.py
  // `_assemble_indexed_tiers`) — there is no pref tier in the stack. The old
  // `visibleTierIndices[1]` assumed a seed whose index 0 was the pref, so a
  // one-tier 20/80 stack read "—" here. The one exception mirrors the worker's
  // `promote_tier_label`: a LEADING 100%-LP band (position 0, GP 0%) is the
  // band it labels "Preferred (to X%)", not a promote, so the initial promote
  // is the band after it. −1 → no promote band is configured at all.
  const initialPromotePos = visibleTierIndices.findIndex((i, pos) => !(pos === 0 && tierGpAt(i) === 0));
  const initialPromoteIdx: number | undefined =
    initialPromotePos >= 0 ? visibleTierIndices[initialPromotePos] : undefined;
  // The hurdles ABOVE the initial promote band, in stack order.
  const additionalHurdleIdx: number[] = initialPromotePos >= 0 ? visibleTierIndices.slice(initialPromotePos + 1) : [];

  // ─── Worker partnership fields (dual-shape: nested objects OR flat export) ──
  const wGp = getEngineField<PartnerReturn>(outputs, 'partnership', 'gp');
  const wLp = getEngineField<PartnerReturn>(outputs, 'partnership', 'lp');
  const wGpEquityFlat = getEngineField<number>(outputs, 'partnership', 'gp_equity_usd');
  const wLpEquityFlat = getEngineField<number>(outputs, 'partnership', 'lp_equity_usd');
  const wTotalEquityFlat = getEngineField<number>(outputs, 'partnership', 'total_equity_usd');
  const wLpPrefPct = getEngineField<number>(outputs, 'partnership', 'lp_pref_pct');
  const wGpIrrFlat = getEngineField<number>(outputs, 'partnership', 'gp_irr')
    ?? getEngineField<number>(outputs, 'partnership', 'gp_irr_after_promote');
  const wLpIrrFlat = getEngineField<number>(outputs, 'partnership', 'lp_irr')
    ?? getEngineField<number>(outputs, 'partnership', 'lp_irr_after_promote');
  const wGpMultipleFlat = getEngineField<number>(outputs, 'partnership', 'gp_multiple')
    ?? getEngineField<number>(outputs, 'partnership', 'gp_equity_multiple');
  const wLpMultipleFlat = getEngineField<number>(outputs, 'partnership', 'lp_multiple')
    ?? getEngineField<number>(outputs, 'partnership', 'lp_equity_multiple');

  const gpEquity = wGp?.contributed_equity ?? wGpEquityFlat;
  const lpEquity = wLp?.contributed_equity ?? wLpEquityFlat;
  const gpIrr = wGp?.irr ?? wGpIrrFlat;
  const lpIrr = wLp?.irr ?? wLpIrrFlat;
  const gpMultiple = wGp?.equity_multiple ?? wGpMultipleFlat;
  const lpMultiple = wLp?.equity_multiple ?? wLpMultipleFlat;
  const gpDist = wGp?.distributions;
  const lpDist = wLp?.distributions;
  const wGpFlows = getEngineField<number[]>(outputs, 'partnership', 'gp_cash_flows');
  const wLpFlows = getEngineField<number[]>(outputs, 'partnership', 'lp_cash_flows');
  // The same test `PartnerCashFlows` applies before it draws a row — the card
  // header may only describe a schedule that is on screen.
  const partnerFlowsUsable = partnerFlowsAreUsable(wGpFlows, wLpFlows);
  // FON-131 — gross contributions / distributions by deal year. Undefined on a
  // run that predates them: the table and the tie-out then read the net
  // streams as before, and the stale-run notice suggests a re-run.
  const grossStreams = partnerFlowsUsable
    ? partnerGrossStreams(
      wGpFlows!.length,
      getEngineField<number[]>(outputs, 'partnership', 'gp_gross_contributions'),
      getEngineField<number[]>(outputs, 'partnership', 'lp_gross_contributions'),
      getEngineField<number[]>(outputs, 'partnership', 'gp_gross_distributions'),
      getEngineField<number[]>(outputs, 'partnership', 'lp_gross_distributions'),
    )
    : undefined;
  const promote = getEngineField<number>(outputs, 'partnership', 'promote_amount')
    ?? getEngineField<number>(outputs, 'partnership', 'promote_earned');

  // FON-72 — the dollar waterfall + reconciliation, straight from the engine.
  const tierAllocations = getEngineField<TierAllocation[]>(outputs, 'partnership', 'tier_allocations');
  const totalDistributableFlat = getEngineField<number>(outputs, 'partnership', 'total_distributable');
  const reconcilesFlag = getEngineField<boolean>(outputs, 'partnership', 'reconciles');
  const catchUpAmount = getEngineField<number>(outputs, 'partnership', 'catch_up_amount');
  // FON-66 — which calendar the waterfall ran on. Drives the one timing
  // sentence under the IRR cards; absent on an older run → no sentence.
  const waterfallPeriod = getEngineField<WaterfallPeriod>(outputs, 'partnership', 'period');
  const irrTimingNote = partnershipIrrTimingNote(waterfallPeriod);

  // FON-67 (D3) — additional equity. A deficit period (negative project cash)
  // is funded by a dated PRO-RATA GP/LP capital call (by ownership split) that
  // adds to unreturned capital, so the preferred return accrues on it. The
  // worker reports the partner draws AFTER the close and the peak equity
  // funded (initial + every draw). All three are ABSENT on runs from before
  // this change — those render "—", never a fabricated $0.
  const gpAdditional = getEngineField<number>(outputs, 'partnership', 'gp_additional_contributions');
  const lpAdditional = getEngineField<number>(outputs, 'partnership', 'lp_additional_contributions');
  const totalContributionsFlat = getEngineField<number>(outputs, 'partnership', 'total_contributions');

  // Deal-level economics come from the Returns engine source-of-truth (levered),
  // never a prototype placeholder.
  const dealIrr = getEngineField<number>(outputs, 'returns', 'levered_irr');
  const dealMoicEngine = getEngineField<number>(outputs, 'returns', 'equity_multiple');
  const holdYears = getEngineField<number>(outputs, 'returns', 'hold_years');
  // QA round 5 (Sam, 2026-12-07) — the deal-level profit before any split is
  // the Returns engine's own figure: Σ cash_flows[1:] − (−cash_flows[0]), the
  // SAME selector ReturnsTab's hero uses. It stands in when the Partnership
  // engine published no totals (Skipped — no terms); LP / GP stay unknown.
  const returnsFlows = getEngineField<number[]>(outputs, 'returns', 'cash_flows');
  const returnsProfit: number | undefined =
    Array.isArray(returnsFlows) && returnsFlows.length >= 2 && returnsFlows.every(has)
      ? returnsFlows.slice(1).reduce((a, b) => a + b, 0) - -returnsFlows[0]
      : undefined;
  // The equity drawn at close — the CAPEX Sources & Uses equity line the
  // Initial Equity Required row says it is. Read from the capital engine when
  // the Partnership engine reported no contributed equity.
  const capitalEquity = getEngineField<number>(outputs, 'capital', 'equity_amount');

  // Wave 3 (B5) — the worker's verdict that the Partnership engine does not
  // apply to this deal as configured: `not_applicable` (no terms at all) or
  // `awaiting_analyst` (terms half-entered; `message` names each tier). Not a
  // failure — the run is blocked on the analyst, so the tab says so neutrally.
  //
  // QA round 5 (review 3, nit E) — ONE predicate, `engineSkipped`, gates every
  // fallback this tab makes when the engine published nothing: the capital
  // engine's equity drawn at close stands in for Initial Equity Required, the
  // Returns engine's levered profit for the Deal-level Total profit, and the
  // additional-contribution notes say the calls are reported once terms are
  // entered. `awaiting_analyst` (half-entered terms) is INCLUDED: each of
  // those figures exists without a split and none of them reads the
  // half-entered terms, so every fallback is as honest there as with no terms.
  const partnershipRow = outputs?.engines?.partnership;
  const engineSkipped = partnershipRow?.status === 'not_applicable';
  // Walk-fix 6 — copy that asserts a result ("plus promote earned", "after the
  // waterfall") is only right for a COMPLETE run; a failed / queued / running
  // row has outputs null while the deal's carried split still supplies gpPct.
  const engineComplete = partnershipRow?.status === 'complete';
  // The engine stamps the rule it split the tiers by. A complete run without
  // the stamp was computed under the earlier class split: its figures keep the
  // earlier wording and the tab says so until the model is re-run.
  const legacyWaterfall = isLegacyWaterfallRun(
    engineComplete, getEngineField<string>(outputs, 'partnership', 'waterfall_convention'),
  );
  const tierCopy = waterfallCopy(legacyWaterfall);
  // No row in hand (first paint, failed GET): nothing is known about the
  // engine, so the header and card notes claim nothing; the empty tables say
  // only why nothing is on screen (loading / could not be read — see
  // `unknownEmptyCopy`). A queued / running row gets the awaiting-run copy.
  const engineUnknown = !partnershipRow;
  const engineInFlight = partnershipRow?.status === 'queued' || partnershipRow?.status === 'running';
  const engineFailed = partnershipRow?.status === 'failed';
  // Walk-fix 8 — with no row in hand the empty tables say why: the envelope is
  // still loading, or it could not be read. A settled envelope with no
  // partnership row keeps the default "run the engine" line.
  const unknownEmptyCopy: string | undefined = !engineUnknown ? undefined
    : !outputsSettled ? EMPTY_TABLE_LOADING
    : outputsError ? EMPTY_TABLE_READ_FAILED
    : undefined;
  const emptyTableCopy: string | undefined = engineSkipped ? undefined
    : engineInFlight ? EMPTY_TABLE_AWAITING_RUN
    : engineFailed ? EMPTY_TABLE_RUN_FAILED
    : unknownEmptyCopy;
  const notApplicable = engineSkipped ? partnershipRow?.not_applicable ?? null : null;
  const termsIncomplete = notApplicable?.reason === 'awaiting_analyst';

  // Derived totals — every value is grounded in an engine field or undefined.
  const totalEquity = (has(gpEquity) && has(lpEquity))
    ? gpEquity + lpEquity
    : wTotalEquityFlat;
  const totalDist = has(totalDistributableFlat)
    ? totalDistributableFlat
    : (has(gpDist) && has(lpDist) ? gpDist + lpDist : undefined);
  // Walk-fix 5 — the Distributions footer may claim reconciliation only when
  // the schedule it points at is on screen and the figures tie: the engine's
  // flag when it carries one, else GP + LP = total within a dollar.
  // FON-131 — with the gross streams, the distribution columns on screen must
  // themselves sum to the partner totals before the footer may claim the tie.
  // Without them (an earlier run) the check is what it always was.
  const grossScheduleTies = grossStreams !== undefined && has(gpDist) && has(lpDist)
    && Math.abs(sumAll(grossStreams.gpOut) - gpDist) < 1 && Math.abs(sumAll(grossStreams.lpOut) - lpDist) < 1;
  const distributionsReconcile = has(gpDist) && has(lpDist) && partnerFlowsUsable && (
    (reconcilesFlag === true && (grossStreams === undefined || grossScheduleTies))
    || (reconcilesFlag === undefined && has(totalDistributableFlat)
      && Math.abs(gpDist + lpDist - totalDistributableFlat) < 1
      // "… to the deal cash flow above": the schedule on screen must sum to the same figures.
      && (grossStreams !== undefined
        ? grossScheduleTies
        : Math.abs(sumFlows(wGpFlows) - gpDist) < 1 && Math.abs(sumFlows(wLpFlows) - lpDist) < 1))
  );
  // FON-141 — the partnership engine's own deal-level multiple (gross
  // distributions ÷ total contributions) ties to the totals on this tab. A
  // run from before the field falls back to what the card showed then.
  const dealMoicPartnership = getEngineField<number>(outputs, 'partnership', 'deal_equity_multiple');
  const dealMoic = has(dealMoicPartnership)
    ? dealMoicPartnership
    : has(dealMoicEngine)
    ? dealMoicEngine
    : (has(totalDist) && has(totalEquity) && totalEquity > 0 ? totalDist / totalEquity : undefined);
  // The reconciliation's Net profit IS total distributions less total
  // contributions — the Returns figure never stands in for it (review,
  // important 2: it would sit beneath two "—" rows, or disagree with a
  // partnership run that lacks total_distributable).
  const dealProfit = (has(totalDist) && has(totalEquity)) ? totalDist - totalEquity : undefined;
  const gpProfit = (has(gpDist) && has(gpEquity)) ? gpDist - gpEquity : undefined;
  const lpProfit = (has(lpDist) && has(lpEquity)) ? lpDist - lpEquity : undefined;

  // FON-67 (D3) — invested-equity breakdown. On a run that reports the
  // additional-contribution fields, ``contributed_equity`` already INCLUDES
  // the draws, so the close draw is total − additional. On an older run the
  // fields are absent: ``contributed_equity`` was the close draw only, and
  // the additional / total-invested rows are unknowable → "—".
  const hasAdditional = has(gpAdditional) && has(lpAdditional);
  const additionalTotal = hasAdditional ? gpAdditional + lpAdditional : undefined;
  const totalContributions = has(totalContributionsFlat)
    ? totalContributionsFlat
    : (hasAdditional ? totalEquity : undefined);
  // QA round 5 (review C) — the capital-engine equity stands in ONLY when the
  // partnership engine was Skipped; a run with terms that published no GP / LP
  // equity prints "—", never another engine's figure.
  const initialEquity = hasAdditional
    ? ((has(totalContributions) && has(additionalTotal)) ? totalContributions - additionalTotal : undefined)
    : (totalEquity ?? (engineSkipped ? capitalEquity : undefined));
  // QA round 5 (review 3, nit F) — on a Skipped engine the Initial equity line
  // is known while Total invested equity is not: the deficit-period calls it
  // adds to are the engine's to report (the deal cash flow already shows
  // deficit periods, so they are not "none"). The total stays "—" with a note
  // saying so, never the initial equity dressed up as the total.
  // Review 4 (important A): the note says "Initial equity is known", so it is
  // shown only when it is — with no capital equity_amount both rows are plain dashes.
  const totalInvestedPending = engineSkipped && !hasAdditional && !has(totalContributions) && has(initialEquity);
  const gpInitialEquity = (has(gpEquity) && has(gpAdditional)) ? gpEquity - gpAdditional : gpEquity;
  const lpInitialEquity = (has(lpEquity) && has(lpAdditional)) ? lpEquity - lpAdditional : lpEquity;

  // Ownership split — an analyst override wins, else derived from the engine's
  // contributed equity, else the term the deal carries (C3), else "—".
  const gpPctOverrideRaw = readOverrideNum(overrides, 'gp_equity_pct', NaN);
  const gpPctOverride = Number.isFinite(gpPctOverrideRaw) ? gpPctOverrideRaw : undefined;
  const gpPctComputed = (has(gpEquity) && has(lpEquity) && gpEquity + lpEquity > 0)
    ? gpEquity / (gpEquity + lpEquity)
    : undefined;
  // While the worker refuses the stored ownership (the pair does not add up,
  // or a share is out of range) the rows show the two shares exactly as
  // stored. A derived complement would hide the very values that fail.
  const refusedOwnership = notApplicable?.ownership ?? null;
  const ownershipRefused = refusedOwnership !== null;
  const gpPct: number | undefined = ownershipRefused
    ? (refusedOwnership.gp ?? undefined)
    : (gpPctOverride ?? gpPctComputed ?? carriedGpPct);
  const lpPct = ownershipRefused
    ? (refusedOwnership.lp ?? undefined)
    : (has(gpPct) ? 1 - gpPct : undefined);

  const prefOverrideRaw = readOverrideNum(overrides, 'pref_rate', NaN);
  const prefOverride = Number.isFinite(prefOverrideRaw) ? prefOverrideRaw : undefined;
  const prefRate: number | undefined = prefOverride ?? (has(wLpPrefPct) ? wLpPrefPct : carriedPrefRate);

  // QA round 5 — the Deal-level card's Total profit (before any split). The
  // partnership engine's own figure when it ran; on a Skipped engine the
  // Returns engine's levered profit stands in, since the deal-level return
  // exists without a split. A partnership run that lacks its totals is
  // neither: "—", never a Returns figure dressed as the waterfall's.
  const dealLevelProfit: number | undefined = has(dealProfit) ? dealProfit : engineSkipped ? returnsProfit : undefined;

  const hasWorkerPartnership = wGp != null || wLp != null
    || (tierAllocations != null && tierAllocations.length > 0)
    || wGpEquityFlat != null || wLpEquityFlat != null
    || wGpIrrFlat != null || wLpIrrFlat != null;

  const hasCatchUp = (has(catchUpAmount) && catchUpAmount > 0)
    || !!tierAllocations?.some((t) => t.kind === 'catch_up');

  // FON-66 (Sam, 9-14) — the allocation preview lists EVERY configured promote
  // tier, in stack order: the engine's row where the waterfall paid dollars
  // through the band, a $0 "not reached" row where it did not (the engine
  // reports only the rows that carry cash, so its output is unchanged), and
  // an "incomplete" row for a half-entered band the engine omits.
  // (Plain derivations — at most MAX_TIERS bands, so no memo is needed.)
  const configuredTiers = visibleTierIndices.map((i) => ({ hurdle: tierHurdleAt(i), gp: tierGpAt(i) }));
  const allocationRows = allocationPreviewRows(tierAllocations, configuredTiers);

  // Dollar-waterfall totals (sum the tier rows; total prefers the engine field).
  const lpAllocTotal = tierAllocations?.reduce((s, t) => s + (t.lp_amount || 0), 0);
  const gpAllocTotal = tierAllocations?.reduce((s, t) => s + (t.gp_amount || 0), 0);
  const allocTotal = has(totalDistributableFlat)
    ? totalDistributableFlat
    : tierAllocations?.reduce((s, t) => s + (t.total_amount || 0), 0);

  // Exit-year distribution = the partner flows of the deal year the sale
  // lands in. The engine publishes that year (`exit_year`, FON-66 review
  // 2026-11-29): on a monthly run with an off-cycle exit the roll-up keeps
  // one row per hold year with zeros AFTER the sale, so the last row is not
  // the exit. A run predating the field falls back to the last row that
  // carries cash.
  const wExitYear = getEngineField<number>(outputs, 'partnership', 'exit_year');
  const exitIndex = partnerExitIndex(wGpFlows, wLpFlows, wExitYear);
  // FON-131 — gross distributions of that year when the run publishes them
  // (a capital call in the exit year is not netted out of the exit proceeds).
  const exitDist = exitIndex === undefined ? undefined
    : grossStreams !== undefined
      ? grossStreams.gpOut[exitIndex] + grossStreams.lpOut[exitIndex]
      : (wGpFlows![exitIndex] ?? 0) + (wLpFlows![exitIndex] ?? 0);
  // The schedule's copy, computed ONCE for the card's header note and its
  // footnote (review 2026-11-29, sixth and seventh passes). The schedule
  // renders `gpFlows.length` rows — not always Returns' hold (a stale
  // partnership run beside a re-run Returns) — so every sentence counts
  // rows, never the hold. Four shapes:
  //   published exit year before the last row → "the modeled disposition
  //     lands in year N; R rows, zeros after the sale";
  //   published exit year beyond the rows (stale schedule) → say so;
  //   no published year (the run did not publish one) → "last cash in year
  //     N" — an inferred row is never called the modeled disposition, whether
  //     it is the last row or not;
  //   published year in the last row → the plain "ends at the modeled
  //     disposition in year N".
  // `exitYearPublished` is the predicate `partnerExitIndex` honours, so the
  // copy and the "/ Exit" row agree; when the published year lies beyond the
  // rows no row is marked "/ Exit" at all. Nothing here reads Returns' hold.
  const scheduleRows = wGpFlows?.length ?? 0;
  const exitYearPublished =
    typeof wExitYear === 'number' && Number.isFinite(wExitYear) && wExitYear >= 1;
  const publishedExitYear = exitYearPublished ? Math.round(wExitYear) : undefined;
  const exitYearNum = exitIndex !== undefined ? exitIndex + 1 : undefined;
  const beforeLastRow = exitIndex !== undefined && exitIndex < scheduleRows - 1;
  const publishedBeyondRows =
    publishedExitYear !== undefined && exitIndex !== undefined && publishedExitYear > scheduleRows;
  let scheduleNote: string;
  let scheduleEnding: string;
  if (publishedBeyondRows) {
    scheduleNote = `By hold year · modeled disposition in year ${publishedExitYear} · this ${scheduleRows}-year schedule predates it`;
    scheduleEnding = `The modeled disposition lands in year ${publishedExitYear}; this ${scheduleRows}-year schedule predates it — re-run the model.`;
  } else if (publishedExitYear !== undefined && exitIndex !== undefined && beforeLastRow) {
    scheduleNote = `By hold year · disposition in year ${exitYearNum} · ${scheduleRows}-year schedule`;
    scheduleEnding = `The modeled disposition lands in year ${exitYearNum}; the schedule runs ${scheduleRows} years and the rows after the sale are zero.`;
  } else if (publishedExitYear === undefined && exitIndex !== undefined) {
    scheduleNote = `By hold year · last cash in year ${exitYearNum} · ${scheduleRows}-year schedule`;
    scheduleEnding = `The last row carrying cash is year ${exitYearNum}; the schedule runs ${scheduleRows} years. This run did not publish the disposition year — re-run the model to name it.`;
  } else {
    const label = exitYearNum !== undefined ? String(exitYearNum) : publishedExitYear !== undefined ? String(publishedExitYear) : '—';
    scheduleNote = `By hold year · close through disposition in year ${label}`;
    scheduleEnding = `The schedule ends at the modeled disposition in year ${label}.`;
  }

  return (
    <div className="flex gap-4">
      <div className="flex-1 min-w-0">
        <IntroCard
          dismissKey="partnership-intro"
          title="The Partnership Engine — equity distribution waterfall"
          body={
            <>
              {EQUITY_PARTNERSHIP_STATEMENT}{' '}
              The waterfall returns capital and pays the
              <span className="font-semibold"> LP investors</span> their preferred return first, then
              promotes the <span className="font-semibold">GP / sponsor</span> on the upside above each
              hurdle.
            </>
          }
        />
        {/* FON-132 — the read failed and no figure is in hand (nothing loaded,
            or an envelope with no figures such as a never-run deal's): the
            same card the Returns / Cash Flow / Scenario tabs show, so the
            empty tables' "Use Retry above" has a Retry to point at. With an
            earlier read's figures on screen, the page-level banner carries
            the Retry instead. Both call the same deal-wide refresh. */}
        {outputsError != null && !hasEngineFigures(outputs) && (
          <div className="mb-4">
            <EngineOutputsError error={outputsError} onRetry={() => refreshEngineOutputs(dealId)} what="the Partnership run" />
          </div>
        )}
        <EngineHeader
          name="Partnership Engine"
          desc="Models GP/LP waterfall structures, promote calculations, and investor distributions."
          outputs={['GP IRR', 'LP IRR', 'GP Promote', '+1']}
          dependsOn="Returns"
          complete={hasWorkerPartnership}
          dealId={dealId}
          engineName="partnership"
          engineRow={partnershipRow ?? null}
          runMode="all"
          onRunStart={() => setComputing(true)}
          onRunComplete={() => {
            setComputing(false);
            setRunToken(Date.now());
          }}
        />

        <WhatJustHappened
          engine="partnership"
          engineLabel="Partnership"
          outputs={outputs}
          previous={previous}
          runToken={runToken}
        />

        {/* Half-entered terms block the run: shown where this tab reports a
            run that did not produce numbers, with the worker's sentence naming
            each tier verbatim. Amber, not red — nothing errored. */}
        {legacyWaterfall && (
          <div
            role="status"
            data-testid="partnership-legacy-waterfall"
            style={{
              border: `1px solid ${palette.border}`, borderLeft: `3px solid ${prov.amber}`, borderRadius: 9,
              background: palette.surfaceTint, padding: '10px 14px', marginBottom: 14, fontSize: 12.5,
              color: palette.ink, lineHeight: 1.5,
            }}
          >
            {LEGACY_WATERFALL_NOTICE}
          </div>
        )}
        {notApplicable && termsIncomplete && (
          <div
            role="status"
            data-testid="partnership-terms-incomplete"
            style={{
              border: `1px solid ${palette.border}`, borderLeft: `3px solid ${prov.amber}`, borderRadius: 9,
              background: palette.surfaceTint, padding: '10px 14px', marginBottom: 14, fontSize: 12.5,
            }}
          >
            <div style={{ fontWeight: 600, color: palette.ink }}>The partnership waterfall is waiting on your terms</div>
            <div style={{ color: palette.textSecondary, marginTop: 3, lineHeight: 1.5 }}>{notApplicable.message}</div>
          </div>
        )}

        <SubTabNav
          items={SUB_TABS.map((t) => ({ id: t.id, label: t.label }))}
          activeId={tab}
          onSelect={(id) => { setTab(id as SubTab); cancelEdit(); }}
          caption={SUB_CAPTION[tab]}
          style={{ marginBottom: 14 }}
        />

        {/* Partnership-terms banner (FON-66 decision D6, 2026-09-09): ONE truthful
            line — manual entry is always available AND JV / operating-agreement
            extraction is live (prose extraction validated on prod 9/5; terms are
            confirmed on the document page before they drive the model). */}
        <ManualInputsBanner onEdit={() => setTab('waterfall')} />
        {/* No partnership terms on the deal at all: the neutral empty state
            (the same card the Future P&L uses for "No projections yet"). The
            sub-tabs stay below so the terms can be entered on Waterfall. */}
        {/* Review 4 (nit E): the card follows `engineSkipped` — the same predicate
            every fallback above takes — so a not_applicable row that carries no
            payload still says the engine was skipped, in generic words. */}
        {engineSkipped && !termsIncomplete && (
          <Card className="p-12 text-center mb-4" data-testid="partnership-not-applicable">
            <Handshake size={22} className="mx-auto text-ink-400 mb-3" aria-hidden="true" />
            <div className="text-[14px] font-semibold text-ink-900">
              {notApplicable ? 'No partnership terms on this deal' : 'The Partnership engine was skipped'}
            </div>
            <p className="text-[12.5px] text-ink-500 mt-1.5 max-w-md mx-auto leading-relaxed">
              {notApplicable?.message ?? PARTNERSHIP_SKIPPED_GENERIC}
            </p>
          </Card>
        )}
        {/* TODO(FON-72): a manual-entry-only preview endpoint would let the
            waterfall/allocation render from unsaved inputs before a full engine
            run. Backend flagged this; endpoint intentionally not built here. */}

        <div className={cn(computing && 'relative pointer-events-none opacity-60')}>
          {tab === 'summary' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              {/* FON-66 (R-071) — Summary header: say plainly what this tab is.
                  Sam's tester: "Partnership should address the equity
                  distribution waterfall between the equity partners and the
                  sponsor." The intro card is dismissable; this line is not. */}
              <div
                data-testid="summary-equity-partnership-header"
                style={{
                  background: palette.surfaceTint, border: `1px solid ${palette.border}`, borderRadius: 9,
                  padding: '10px 14px', display: 'flex', gap: 12, alignItems: 'baseline', flexWrap: 'wrap',
                }}
              >
                <span style={{
                  fontSize: 10, fontWeight: 700, letterSpacing: '.05em', color: palette.eyebrow,
                  textTransform: 'uppercase', whiteSpace: 'nowrap',
                }}>
                  Equity partnership
                </span>
                <span style={{ fontSize: 12.5, color: palette.ink, lineHeight: 1.5, flex: '1 1 420px' }}>
                  {EQUITY_PARTNERSHIP_STATEMENT}
                </span>
              </div>

              {/* Equity Structure + Waterfall Terms */}
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(430px,1fr))', gap: 14 }}>
                {/* FON-66 §1 (Sam, 9/11): the Summary showed ONE "Total Equity
                    → CAPEX" row whose number included the deficit-period
                    capital calls, while the Investment page it links to shows
                    the close draw — "the Summary label is simply conflating
                    initial equity with subsequent capital calls." The bridge
                    already existed on Cash Flows; the Summary now carries it
                    too, and the "→ CAPEX" link sits on the INITIAL row,
                    the one number Investment actually owns. */}
                <SectionCard title="Equity Structure" note="Initial equity comes from the deal financing; later calls come from the waterfall">
                  <KeyRow
                    label="Initial Equity Required"
                    dot={dotState('total_equity_usd', 'linked')}
                    value={money(initialEquity)}
                    valueColor={prov.green}
                    link={{ label: '→ CAPEX', tab: 'investment', sub: 'sources-and-uses' }}
                    note={initialEquityNote(engineComplete ? initialEquity : undefined, capitalEquity)}
                  />
                  <KeyRow
                    label="Additional Contributions"
                    dot="calculated"
                    value={money(additionalTotal)}
                    valueColor={prov.gray}
                    link={{ label: '→ Partner Cash Flows', tab: 'partnership', sub: 'cash-flows' }}
                    note={
                      hasAdditional
                        ? 'Deficit periods funded as dated pro-rata GP/LP capital calls — the preferred return accrues on them'
                        : engineSkipped
                          // QA round 5 — Skipped: nothing to re-run until terms exist.
                          ? ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS
                          // Walk-fix 7 — "re-run" is advice for a COMPLETE run that predates
                          // the tracking; a queued / running / failed / unknown row gets none.
                          : engineInFlight ? ADDITIONAL_CONTRIBUTIONS_AWAITING_RUN
                          : engineFailed ? ADDITIONAL_CONTRIBUTIONS_RUN_FAILED
                          : engineComplete ? ADDITIONAL_CONTRIBUTIONS_LEGACY_RUN
                          : undefined
                    }
                  />
                  <KeyRow
                    label="Total Invested Equity"
                    dot="calculated"
                    value={money(totalContributions)}
                    valueColor={prov.black}
                    bold
                    note={
                      totalInvestedPending
                        ? TOTAL_INVESTED_EQUITY_AWAITING_TERMS
                        : 'Initial equity plus every later call — the basis the equity multiple is struck on'
                    }
                  />
                  <KeyRow
                    label="GP / Sponsor Ownership"
                    dot={has(gpPct) ? 'assumption' : 'awaiting_data'}
                    editable={liveMode}
                    editing={editing === 'gpPct-sum'}
                    draft={draft}
                    onStart={() => startEdit('gpPct-sum', gpPct ?? null)}
                    onClear={hasOverride('gp_equity_pct') || hasOverride('lp_equity_pct') ? () => onClearOverride(['gp_equity_pct', 'lp_equity_pct']) : undefined}
                    onDraft={setDraft}
                    onCommit={() => commitPct('gp_equity_pct', 'lp_equity_pct', ownershipRefused)}
                    onCancel={cancelEdit}
                    requireNote={requiresNote('gp_equity_pct')}
                    justification={note}
                    onJustification={setNote}
                    value={pctv(gpPct, 0)}
                    valueColor={has(gpPct) ? prov.blue : prov.muted}
                  />
                  <KeyRow
                    label="LP Investor Ownership"
                    dot={has(lpPct) ? 'calculated' : 'awaiting_data'}
                    value={pctv(lpPct, 0)}
                    valueColor={prov.gray}
                  />
                  {/* Totals, so GP + LP ties to Total Invested Equity above;
                      the sub-line names the close draw so the split reconciles
                      against Initial Equity Required as well. */}
                  <KeyRow
                    label="GP Contribution"
                    dot="calculated"
                    value={money(gpEquity)}
                    valueColor={prov.gray}
                    note={hasAdditional ? `${money(gpInitialEquity)} at close` : undefined}
                  />
                  <KeyRow
                    label="LP Contribution"
                    dot="calculated"
                    value={money(lpEquity)}
                    valueColor={prov.gray}
                    note={hasAdditional ? `${money(lpInitialEquity)} at close` : undefined}
                  />
                </SectionCard>

                <SectionCard title="Waterfall Terms" note="Your inputs — manual entry, or JV-agreement terms confirmed on the document page">
                  <KeyRow
                    label="Preferred Return"
                    dot={has(prefRate) ? 'assumption' : 'awaiting_data'}
                    editable={liveMode}
                    editing={editing === 'pref-sum'}
                    draft={draft}
                    onStart={() => startEdit('pref-sum', prefRate ?? null)}
                    onClear={hasOverride('pref_rate') ? () => onClearOverride(['pref_rate']) : undefined}
                    onDraft={setDraft}
                    onCommit={() => commitPct('pref_rate')}
                    onCancel={cancelEdit}
                    requireNote={requiresNote('pref_rate')}
                    justification={note}
                    onJustification={setNote}
                    value={pctv(prefRate, 0)}
                    valueColor={has(prefRate) ? prov.blue : prov.muted}
                  />
                  <KeyRow
                    label="Compounding"
                    dot="assumption"
                    value={compounding}
                    valueColor={prov.blue}
                    note="Edit in the Waterfall tab"
                  />
                  <KeyRow
                    label="GP Catch-Up"
                    dot="assumption"
                    value={hasCatchUp ? 'Full catch-up until GP promote share met · counted inside the promote figure' : 'None configured'}
                    valueColor={hasCatchUp ? prov.blue : prov.muted}
                  />
                  {/* FON-66 (Sam, 2026-09-09) — this row is the GP share of the FIRST
                      promote tier above the pref (a single tier, not a multi-tier
                      summary — "Additional Hurdles" below covers the rest), so it is
                      labelled "Initial Promote Split: 20% GP". That tier is
                      waterfall[0] (see `initialPromotePos`): a one-tier 20/80 stack
                      reads "20% GP", not "—". "—" only when the band's split is
                      not entered yet; "None configured" when no promote band exists. */}
                  <KeyRow
                    label="Initial Promote Split"
                    dot="assumption"
                    value={initialPromoteIdx == null
                      ? 'None configured'
                      : tierGpAt(initialPromoteIdx) == null
                        ? '—'
                        : tierCopy.initialSplit(pctv(tierGpAt(initialPromoteIdx), 0))}
                    valueColor={initialPromoteIdx == null ? prov.muted : prov.blue}
                    note="Edit in the Waterfall tab"
                  />
                  {/* The hurdles ABOVE the initial promote band: the next band's
                      hurdle and how many further bands there are. A one-tier
                      stack has none. */}
                  <KeyRow
                    label="Additional Hurdles"
                    dot="calculated"
                    value={additionalHurdleIdx.length === 0
                      ? 'None'
                      : `${pctv(tierHurdleAt(additionalHurdleIdx[0]), 0)} LP IRR · +${additionalHurdleIdx.length} tier${additionalHurdleIdx.length === 1 ? '' : 's'}`}
                    valueColor={additionalHurdleIdx.length === 0 ? prov.muted : prov.gray}
                  />
                </SectionCard>
              </div>

              {/* FON-66 (R-071) — the distribution waterfall itself (each tier's
                  hurdle and LP / GP split) sits ABOVE the partner-return KPIs,
                  so the waterfall between the equity partners and the sponsor
                  is visible without switching sub-tabs. Read-only here: the
                  SAME tiers, overrides and seed as the Waterfall sub-tab (one
                  component, one override path) — edits happen there. */}
              <SectionCard
                title="Distribution Waterfall — equity partners and sponsor"
                note={
                  <span
                    onClick={() => setTab('waterfall')}
                    style={{ fontSize: 11.5, color: palette.linkBlue, fontWeight: 600, cursor: 'pointer' }}
                  >
                    Edit tiers on Waterfall →
                  </span>
                }
                data-testid="summary-waterfall-tiers"
              >
                <div style={{ fontSize: 11.5, color: palette.textSecondary, lineHeight: 1.5, marginBottom: 6 }}>
                  Each distribution is allocated tier by tier between the LP investors and the GP / sponsor:
                  {/* QA round 5 — no rate until terms exist: "the preferred return", never "the — preferred return". */}
                  capital back first, then the {has(prefRate) ? `${pctv(prefRate, 0)} ` : ''}preferred return,{' '}
                  {tierCopy.summaryIntro}
                </div>
                <PromoteWaterfall
                  readOnly
                  copy={tierCopy}
                  prefRate={prefRate}
                  carriedTierList={carriedTiers}
                  hasCatchUp={hasCatchUp}
                  liveMode={liveMode}
                  overrides={overrides}
                  editing={editing}
                  draft={draft}
                  setDraft={setDraft}
                  note={note}
                  setNote={setNote}
                  startEdit={startEdit}
                  cancelEdit={cancelEdit}
                  commitPct={commitPct}
                  onClearOverride={onClearOverride}
                  tierCount={tierCount}
                  tierIndices={visibleTierIndices}
                  onAddTier={onAddTier}
                  onRemoveTier={onRemoveTier}
                />
              </SectionCard>

              {/* Partner Returns — deal, LP, GP cards */}
              <SectionCard title="Partner Returns" note={engineSkipped ? PARTNER_RETURNS_AWAITING_TERMS_NOTE : engineComplete ? PARTNER_RETURNS_NOTE : engineFailed ? PARTNER_RETURNS_RUN_FAILED_NOTE : engineUnknown ? undefined : PARTNER_RETURNS_AWAITING_RUN_NOTE}>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(250px,1fr))', gap: 12, marginTop: 4 }}>
                  <MetricCard
                    title="Deal level"
                    note="Before the partnership split — what the investment itself generates."
                    metrics={[
                      { label: 'IRR', value: pctv(dealIrr), size: 18 },
                      { label: 'MOIC', value: multv(dealMoic), size: 18, note: dealMoicBasisNote(dealMoicPartnership, dealMoicEngine) },
                      { label: 'Total profit', value: money(dealLevelProfit), size: 14 },
                    ]}
                  />
                  <MetricCard
                    title="LP investors"
                    note={engineSkipped
                      ? (has(lpPct) ? lpShareKnownAwaitingWaterfall(pctv(lpPct, 0)) : LP_SHARE_AWAITING_TERMS_NOTE)
                      : engineUnknown ? undefined
                      : engineFailed ? lpShareRunFailed(has(lpPct) ? pctv(lpPct, 0) : undefined)
                      : !engineComplete ? lpShareAwaitingRun(has(lpPct) ? pctv(lpPct, 0) : undefined)
                      : has(lpPct) ? `${pctv(lpPct, 0)} of the equity · receives pref before any promote is paid.` : LP_SHARE_NOT_PUBLISHED_NOTE}
                    metrics={[
                      { label: 'LP IRR', value: pctv(lpIrr), size: 18 },
                      { label: 'LP MOIC', value: multv(lpMultiple), size: 18 },
                      { label: 'LP profit', value: money(lpProfit), size: 14 },
                    ]}
                  />
                  <MetricCard
                    title="GP / sponsor"
                    accent
                    note={engineSkipped
                      ? (has(gpPct) ? gpShareKnownAwaitingWaterfall(pctv(gpPct, 0)) : GP_SHARE_AWAITING_TERMS_NOTE)
                      : engineUnknown ? undefined
                      : engineFailed ? gpShareRunFailed(has(gpPct) ? pctv(gpPct, 0) : undefined)
                      : !engineComplete ? gpShareAwaitingRun(has(gpPct) ? pctv(gpPct, 0) : undefined)
                      : has(gpPct) ? `Co-invest of ${pctv(gpPct, 0)} plus the promote earned through the waterfall${hasCatchUp ? ' — one figure that already includes the GP catch-up' : ''}.` : GP_SHARE_NOT_PUBLISHED_NOTE}
                    metrics={[
                      { label: 'GP IRR', value: pctv(gpIrr), size: 18 },
                      { label: 'GP MOIC', value: multv(gpMultiple), size: 18 },
                      { label: 'Total GP profit', value: money(gpProfit), size: 14 },
                      // QA round 6 — the total stays; the note says the catch-up is inside it.
                      { label: 'Promote / carry earned', value: money(promote), size: 14, note: promoteCompositionNote(promote, catchUpAmount) },
                      { label: 'GP co-invest', value: pctv(gpPct, 0), size: 14 },
                    ]}
                  />
                </div>
                {irrTimingNote && (
                  <div
                    data-testid="partnership-irr-timing-footnote"
                    style={{ fontSize: 11, color: palette.textMuted, lineHeight: 1.5, marginTop: 10 }}
                  >
                    {irrTimingNote}
                  </div>
                )}
              </SectionCard>

              {/* Waterfall Allocation Preview — the dollar waterfall */}
              <SectionCard
                title="Waterfall Allocation Preview"
                note={
                  <span
                    onClick={() => setTab('waterfall')}
                    style={{ fontSize: 11.5, color: palette.linkBlue, fontWeight: 600, cursor: 'pointer' }}
                  >
                    View / edit waterfall →
                  </span>
                }
              >
                <AllocationTable
                  incompleteStatus={tierCopy.incompleteStatus}
                  emptyMessage={engineSkipped ? ALLOCATION_PREVIEW_AWAITING_TERMS : emptyTableCopy}
                  allocations={allocationRows}
                  lpTotal={lpAllocTotal}
                  gpTotal={gpAllocTotal}
                  total={allocTotal}
                  reconciles={reconcilesFlag === true}
                  // Sam QA 2026-11-27 — name a catch-up only when the
                  // waterfall has one (deal b67bfdee has none).
                  // QA round 6 — with a catch-up, say it is part of the promote figure, not added to it.
                  footnote={`Allocation of all projected distributions${has(holdYears) ? ` across the ${holdYears}-year hold` : ''}. The promote applies only to residual proceeds above the preferred return.${tierCopy.allocationNote(hasCatchUp)}`}
                />
              </SectionCard>
            </div>
          )}

          {tab === 'waterfall' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              {/* Ownership & Preferred Return */}
              <SectionCard
                title="Ownership & Preferred Return"
                note="Entered by you — Fondok does not read the JV agreement in this release"
              >
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(320px,1fr))', gap: '0 32px' }}>
                  <KeyRow
                    label="GP / Sponsor Ownership"
                    dot={has(gpPct) ? 'assumption' : 'awaiting_data'}
                    editable={liveMode}
                    editing={editing === 'gpPct-wf'}
                    draft={draft}
                    onStart={() => startEdit('gpPct-wf', gpPct ?? null)}
                    onClear={hasOverride('gp_equity_pct') || hasOverride('lp_equity_pct') ? () => onClearOverride(['gp_equity_pct', 'lp_equity_pct']) : undefined}
                    onDraft={setDraft}
                    onCommit={() => commitPct('gp_equity_pct', 'lp_equity_pct', ownershipRefused)}
                    onCancel={cancelEdit}
                    requireNote={requiresNote('gp_equity_pct')}
                    justification={note}
                    onJustification={setNote}
                    value={pctv(gpPct, 0)}
                    valueColor={has(gpPct) ? prov.blue : prov.muted}
                  />
                  <KeyRow label="LP Investor Ownership" dot={has(lpPct) ? 'calculated' : 'awaiting_data'} value={pctv(lpPct, 0)} valueColor={prov.gray} />
                  <KeyRow
                    label="Preferred Return"
                    dot={has(prefRate) ? 'assumption' : 'awaiting_data'}
                    editable={liveMode}
                    editing={editing === 'pref-wf'}
                    draft={draft}
                    onStart={() => startEdit('pref-wf', prefRate ?? null)}
                    onClear={hasOverride('pref_rate') ? () => onClearOverride(['pref_rate']) : undefined}
                    onDraft={setDraft}
                    onCommit={() => commitPct('pref_rate')}
                    onCancel={cancelEdit}
                    requireNote={requiresNote('pref_rate')}
                    justification={note}
                    onJustification={setNote}
                    value={pctv(prefRate, 0)}
                    valueColor={has(prefRate) ? prov.blue : prov.muted}
                  />
                  <CompoundingRow value={compounding} onChange={setCompounding} />
                </div>
              </SectionCard>

              {/* Promote Waterfall — typed tiers (ROC / Preferred / Catch-Up / Promote) */}
              <SectionCard title="Promote Waterfall">
                <PromoteWaterfall
                  copy={tierCopy}
                  prefRate={prefRate}
                  carriedTierList={carriedTiers}
                  hasCatchUp={hasCatchUp}
                  liveMode={liveMode}
                  overrides={overrides}
                  editing={editing}
                  draft={draft}
                  setDraft={setDraft}
                  note={note}
                  setNote={setNote}
                  startEdit={startEdit}
                  cancelEdit={cancelEdit}
                  commitPct={commitPct}
                  onClearOverride={onClearOverride}
                  tierCount={tierCount}
                  tierIndices={visibleTierIndices}
                  onAddTier={onAddTier}
                  onRemoveTier={onRemoveTier}
                />
              </SectionCard>

              {/* Allocation of Projected Proceeds — the dollar waterfall */}
              <SectionCard
                title="Allocation of Projected Proceeds"
                note={engineSkipped ? ALLOCATION_PREVIEW_AWAITING_TERMS_NOTE : allocationRows.length > 0 ? 'Calculated from the tiers above and the modeled deal cash flow' : undefined}
              >
                <AllocationTable
                  incompleteStatus={tierCopy.incompleteStatus}
                  emptyMessage={engineSkipped ? ALLOCATION_PREVIEW_AWAITING_TERMS : emptyTableCopy}
                  allocations={allocationRows}
                  lpTotal={lpAllocTotal}
                  gpTotal={gpAllocTotal}
                  total={allocTotal}
                  reconciles={reconcilesFlag === true}
                />
              </SectionCard>
            </div>
          )}

          {tab === 'cash-flows' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <SectionCard
                variant="title"
                title="Partner Cash Flows"
                note={engineSkipped ? PARTNER_CASH_FLOWS_AWAITING_TERMS_NOTE : partnerFlowsUsable ? scheduleNote : undefined}
              >
                <PartnerCashFlows
                  emptyMessage={engineSkipped ? PARTNER_CASH_FLOWS_AWAITING_TERMS : emptyTableCopy}
                  gpEquity={gpEquity}
                  lpEquity={lpEquity}
                  gpInitialEquity={gpInitialEquity}
                  lpInitialEquity={lpInitialEquity}
                  gpFlows={wGpFlows}
                  lpFlows={wLpFlows}
                  gross={grossStreams}
                  netOnlyNote={engineComplete && grossStreams === undefined ? PARTNER_CASH_FLOWS_NET_ONLY_NOTE : undefined}
                  exitIndex={publishedBeyondRows ? undefined : exitIndex}
                  markExitRow={!publishedBeyondRows && exitIndex !== undefined}
                  scheduleEnding={scheduleEnding}
                  gpDist={gpDist}
                  lpDist={lpDist}
                  totalDist={totalDist}
                />
              </SectionCard>

              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(360px,1fr))', gap: 14 }}>
                <ReconCard
                  title="Contributions, distributions and profit"
                  note="Net profit is total distributions less total contributions — not a cash-flow total."
                  rows={[
                    { label: 'Total contributions', value: money(totalEquity) },
                    { label: 'Total distributions', value: money(totalDist) },
                    { label: 'Net profit', value: money(dealProfit), total: true },
                  ]}
                />
                <ReconCard
                  title="Invested equity"
                  note={
                    hasAdditional
                      ? 'Initial equity is drawn at close. A deficit period is funded as a dated pro-rata GP/LP capital call (by ownership split) that adds to unreturned capital — the preferred return accrues on it.'
                      : engineSkipped
                        // QA round 5 (review, important 1) — Skipped: the same sentence as the Summary row.
                        ? ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS
                        : engineInFlight ? ADDITIONAL_CONTRIBUTIONS_AWAITING_RUN
                        : engineFailed ? ADDITIONAL_CONTRIBUTIONS_RUN_FAILED
                        : engineComplete ? ADDITIONAL_CONTRIBUTIONS_LEGACY_RUN
                        : undefined
                  }
                  rows={[
                    { label: 'Initial equity required', value: money(initialEquity) },
                    // FON-67 (D3) — read from the engine; "—" when the run predates
                    // the fields. Muted only when the engine reports no draws.
                    { label: 'Additional contributions — GP', value: money(gpAdditional), muted: has(gpAdditional) && gpAdditional === 0 },
                    { label: 'Additional contributions — LP', value: money(lpAdditional), muted: has(lpAdditional) && lpAdditional === 0 },
                    { label: 'Additional contributions', value: money(additionalTotal), muted: has(additionalTotal) && additionalTotal === 0 },
                    {
                      label: 'Total invested equity',
                      value: money(totalContributions),
                      total: true,
                      // QA round 5 (review 3, nit F) — the dash under a known initial equity says why.
                      note: totalInvestedPending ? TOTAL_INVESTED_EQUITY_AWAITING_TERMS : undefined,
                    },
                    { label: 'GP share', value: money(gpEquity) },
                    { label: 'LP share', value: money(lpEquity) },
                  ]}
                />
                <ReconCard
                  title="Distributions"
                  // The reconciliation claim needs the table it points at on screen and
                  // the engine's own flag; an envelope without the flag earns it only by
                  // a local tie-out (GP + LP = total, to the dollar).
                  note={engineSkipped ? DISTRIBUTIONS_AWAITING_TERMS_NOTE : distributionsReconcile ? DISTRIBUTIONS_RECONCILE_NOTE : undefined}
                  rows={[
                    { label: 'Operating distributions', value: (has(totalDist) && has(exitDist)) ? money(totalDist - exitDist) : '—' },
                    { label: 'Exit distributions', value: money(exitDist) },
                    { label: 'Total distributions', value: money(totalDist), total: true },
                    { label: 'GP distributions', value: money(gpDist) },
                    { label: 'LP distributions', value: money(lpDist) },
                  ]}
                />
              </div>
            </div>
          )}

          {computing && (
            <div className="absolute inset-0 bg-bg/60 backdrop-blur-[1px] flex items-start justify-center pt-12 rounded-md">
              <span className="inline-flex items-center gap-2 px-3 py-1.5 bg-white border border-border rounded-md shadow-card text-[12.5px] font-medium text-ink-700">
                <span className="w-1.5 h-1.5 rounded-full bg-brand-500 animate-pulse" />
                Recomputing…
              </span>
            </div>
          )}
        </div>
        <EngineRunHistory dealId={dealId} seedDemo />
      </div>
      <EngineRightRail />
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────
// Partnership-terms banner (canonical blue card between the sub-tabs and body).
// FON-66 D6 — a single truthful statement. Previously two rows said "manual only"
// and then "LIVE · document extraction", which contradicted each other.
// ─────────────────────────────────────────────────────────────────────
function ManualInputsBanner({ onEdit }: { onEdit: () => void }) {
  return (
    <div style={{
      background: 'oklch(97.5% 0.015 250)', border: '1px solid #dbe3f5', borderRadius: 9,
      padding: '12px 16px', marginBottom: 14, display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap',
    }}>
      <span style={{
        display: 'flex', alignItems: 'center', gap: 6, fontSize: 10, fontWeight: 700,
        letterSpacing: '.05em', color: palette.linkBlue, textTransform: 'uppercase', whiteSpace: 'nowrap',
      }}>
        <span style={{ width: 8, height: 8, borderRadius: '50%', background: prov.blue, display: 'inline-block' }} />
        Partnership terms
      </span>
      <span style={{ fontSize: 12.5, color: palette.ink, lineHeight: 1.5 }}>
        Manual entry always available · JV / operating-agreement extraction live — upload the
        agreement in the Data Room and confirm the extracted terms on the document page.
      </span>
      <button
        onClick={onEdit}
        style={{
          marginLeft: 'auto', background: palette.inkNavy, color: '#fff', border: 'none',
          borderRadius: radius.button, padding: '6px 13px', fontSize: 11.5, fontWeight: 600,
          cursor: 'pointer', fontFamily: 'inherit', whiteSpace: 'nowrap',
        }}
      >
        Edit assumptions →
      </button>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────
// Key/value row — dot · label · optional link · value (editable inline).
// ─────────────────────────────────────────────────────────────────────
interface KeyRowProps {
  label: string;
  dot: ValueState;
  value: ReactNode;
  valueColor?: string;
  bold?: boolean;
  note?: string;
  /** FON-66 — `sub` names the target's sub-tab: Sam asked for "→ Investment"
   *  to land on Investment → Sources & Uses, where the initial equity
   *  requirement actually lives. */
  link?: { label: string; tab: string; sub?: string };
  editable?: boolean;
  editing?: boolean;
  draft?: string;
  onStart?: () => void;
  onDraft?: (v: string) => void;
  onCommit?: () => void;
  onCancel?: () => void;
  /** FON-66 (Sam, 2026-11-16) — set only while the row carries an override. */
  onClear?: () => void;
  /** FON-74 — the analyst justification for this row's override. */
  requireNote?: boolean;
  justification?: string;
  onJustification?: (v: string) => void;
  justificationTestId?: string;
}

function KeyRow(p: KeyRowProps) {
  return (
    <>
      <div style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12,
        fontSize: 13, padding: '7px 0', borderBottom: `1px solid ${palette.hairlineRow}`,
      }}>
        <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
          <ProvenanceDot state={p.dot} size={8} />
          <span style={{ color: palette.textSecondary, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {p.label}
          </span>
          {p.link && (
            <a href={`?tab=${p.link.tab}${p.link.sub ? `&sub=${p.link.sub}` : ''}`} style={{ fontSize: 10.5, color: palette.linkBlue, fontWeight: 600, whiteSpace: 'nowrap', textDecoration: 'none' }}>
              {p.link.label}
            </a>
          )}
        </span>
        {p.editing ? (
          <InlineEditor
            draft={p.draft ?? ''}
            width={120}
            onDraft={p.onDraft}
            onCommit={p.onCommit}
            onCancel={p.onCancel}
            onClear={p.onClear}
            requireNote={p.requireNote}
            note={p.justification}
            onNote={p.onJustification}
            noteTestId={p.justificationTestId}
          />
        ) : (
          <span
            onClick={p.editable ? p.onStart : undefined}
            style={{
              color: p.valueColor ?? palette.ink,
              fontWeight: p.bold ? 700 : 400,
              textDecoration: p.editable ? 'underline dotted' : undefined,
              cursor: p.editable ? 'pointer' : 'default',
              fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap', flexShrink: 0,
            }}
          >
            {p.value}
          </span>
        )}
      </div>
      {p.note && (
        <div style={{ fontSize: 10.5, color: palette.textMuted, padding: '0 0 6px 15px', lineHeight: 1.45 }}>
          {p.note}
        </div>
      )}
    </>
  );
}

// Compounding — canonical <select> (display-only workspace control).
function CompoundingRow({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <div style={{
      display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12,
      fontSize: 13, padding: '7px 0', borderBottom: `1px solid ${palette.hairlineRow}`,
    }}>
      <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
        <ProvenanceDot state="assumption" size={8} />
        <span style={{ color: palette.textSecondary, whiteSpace: 'nowrap' }}>Compounding</span>
      </span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-label="Compounding"
        style={{
          fontSize: 12, fontFamily: 'inherit', fontWeight: 600, color: prov.blue,
          background: palette.surfaceTint, border: '1px solid #e2e1dc', borderRadius: radius.button,
          padding: '4px 8px', cursor: 'pointer',
        }}
      >
        {COMPOUNDING_OPTIONS.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    </div>
  );
}

// Shared inline percent editor — the canonical input + Save · Cancel pair.
// FON-66 §1: Esc, Cancel and a click anywhere outside all discard the draft
// without a network call; Save runs the no-op guard in `commitPct` first.
function InlineEditor({
  draft, width, onDraft, onCommit, onCancel, onClear, requireNote, note, onNote, noteTestId,
}: {
  draft: string;
  width: number;
  onDraft?: (v: string) => void;
  onCommit?: () => void;
  onCancel?: () => void;
  /** FON-66 (Sam, 2026-11-16) — present only while the field carries an
   *  analyst override: "Clear override" reverts it to the sourced term.
   *  Clearing the input and saving is NOT a clear (an empty draft just closes
   *  the editor), which is what Sam ran into. */
  onClear?: () => void;
  /** FON-74 — this key routes into engine input, so Save needs a reason. */
  requireNote?: boolean;
  note?: string;
  onNote?: (v: string) => void;
  noteTestId?: string;
}) {
  const outsideRef = useCancelOnOutside(true, () => onCancel?.());
  return (
    <span ref={outsideRef} style={{ display: 'flex', alignItems: requireNote ? 'flex-start' : 'center', gap: 6, flexShrink: 0 }}>
      <input
        autoFocus
        value={draft}
        onChange={(e) => onDraft?.(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') onCommit?.();
          if (e.key === 'Escape') onCancel?.();
        }}
        inputMode="decimal"
        aria-label="percent"
        style={{ ...inlineEditInputStyle, width }}
      />
      <InlineEditControls
        onSave={() => onCommit?.()}
        onCancel={() => onCancel?.()}
        note={requireNote ? note ?? '' : undefined}
        onNote={requireNote ? onNote : undefined}
        noteTestId={noteTestId}
      />
      {onClear && (
        <button
          type="button"
          onClick={onClear}
          aria-label="Clear override"
          title="Clear override — revert this term to the value the deal carries (none → awaiting input)"
          style={{
            background: 'transparent', border: `1px solid ${palette.border}`, borderRadius: radius.control,
            padding: '4px 8px', fontSize: 11, fontWeight: 600, color: palette.textMuted,
            cursor: 'pointer', fontFamily: 'inherit', whiteSpace: 'nowrap',
          }}
        >
          Clear override
        </button>
      )}
    </span>
  );
}

// ─────────────────────────────────────────────────────────────────────
// Partner Returns metric card (Deal / LP / GP).
// ─────────────────────────────────────────────────────────────────────
function MetricCard({
  title, note, metrics, accent,
}: {
  title: string;
  /** Omitted while nothing is known about the engine (walk-fix 7). */
  note?: string;
  /** `note` — QA round 6: a line under one figure saying what is inside it. */
  metrics: { label: string; value: ReactNode; size: number; note?: string | null }[];
  accent?: boolean;
}) {
  return (
    <div style={{
      border: `1px solid ${accent ? '#dbe3f5' : palette.border}`,
      background: accent ? 'oklch(97.5% 0.015 250)' : palette.cardWhite,
      borderRadius: 9, padding: '14px 16px',
    }}>
      <div style={{
        fontSize: 10, fontWeight: 700, letterSpacing: '.05em',
        color: accent ? palette.linkBlue : palette.eyebrow, textTransform: 'uppercase', marginBottom: 10,
      }}>
        {title}
      </div>
      {metrics.map((m) => (
        <div key={m.label} style={{ padding: '5px 0', borderBottom: `1px solid ${palette.hairlineSection}` }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12 }}>
            <span style={{ fontSize: 12, color: palette.textSecondary }}>{m.label}</span>
            <span style={{ fontSize: m.size, fontWeight: 700, color: palette.ink, fontVariantNumeric: 'tabular-nums' }}>
              {m.value}
            </span>
          </div>
          {m.note && (
            <div data-testid="metric-note" style={{ fontSize: 10.5, color: palette.textMuted, lineHeight: 1.45, marginTop: 2 }}>
              {m.note}
            </div>
          )}
        </div>
      ))}
      {note && <div style={{ fontSize: 10.5, color: palette.textMuted, marginTop: 8, lineHeight: 1.45 }}>{note}</div>}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────
// Allocation of Projected Proceeds — the dollar waterfall (Tier / LP / GP /
// Allocated proceeds) with a "Reconciles ✓" badge. Reads tier_allocations[].
// ─────────────────────────────────────────────────────────────────────
const ALLOC_GRID = 'minmax(190px,1.6fr) minmax(110px,1fr) minmax(110px,1fr) minmax(120px,1fr)';

// FON-66 (Sam's QA, 2026-11-23) — each row is shown under `displayLabel`: the
// Promote Waterfall tier table's name for the same band ("Promote — to 12% LP
// IRR"), computed once in `allocationPreviewRows` from the configured stack.
// The engine's positional label ("Tier 1 (to 12%)") stays on `label` as the
// key the rows are matched by and is no longer displayed, so the old
// "renumber Tier N to visible order" display pass is gone with it: the name
// carries the hurdle, not a position.
function AllocationTable({
  allocations, lpTotal, gpTotal, total, reconciles, footnote, emptyMessage, incompleteStatus,
}: {
  /** The caption on a half-entered tier (see `waterfallCopy`). */
  incompleteStatus: string;
  /** Empty-state copy by engine state — Skipped (any not_applicable row: no
   *  terms, or terms half-entered), queued / running, failed, envelope still
   *  loading, envelope unreadable. Absent, the default "run the engine" line
   *  prints: a complete run that published no rows, or a settled envelope
   *  with no partnership row at all. */
  emptyMessage?: string;
  /** FON-66 — every configured tier (see `allocationPreviewRows`), not only
   *  the rows the engine reported dollars for. */
  allocations: AllocationPreviewRow[] | undefined;
  lpTotal: number | undefined;
  gpTotal: number | undefined;
  total: number | undefined;
  reconciles: boolean;
  footnote?: string;
}) {
  if (!allocations || allocations.length === 0) {
    return (
      <div style={{ fontSize: 12.5, color: palette.textMuted, padding: '10px 0' }}>
        {emptyMessage ?? 'Run the Partnership engine to populate the allocation of projected proceeds.'}
      </div>
    );
  }
  const cell = (v: number | undefined, color: string, weight: number): ReactNode => (
    <span style={{ textAlign: 'right', color, fontWeight: weight, fontVariantNumeric: 'tabular-nums' }}>
      {money(v)}
    </span>
  );
  // A band the engine never ran (half-entered) has no amount to show — "—",
  // never a fabricated $0. A band it ran but never reached is a true $0.
  const dash = (): ReactNode => (
    <span style={{ textAlign: 'right', color: palette.textFaint, fontVariantNumeric: 'tabular-nums' }}>—</span>
  );
  const caption = (status: AllocationPreviewRow['status']): ReactNode => {
    if (status === 'reached') return null;
    const text = status === 'incomplete' ? incompleteStatus : 'not reached';
    return (
      <span style={{ fontSize: 10.5, color: status === 'incomplete' ? prov.amber : palette.textFaint, whiteSpace: 'nowrap' }}>
        {text}
      </span>
    );
  };
  return (
    <>
      <div style={{
        display: 'grid', gridTemplateColumns: ALLOC_GRID, fontSize: 10, fontWeight: 700,
        letterSpacing: '.05em', color: palette.textFaint, textTransform: 'uppercase',
        paddingBottom: 7, borderBottom: `1px solid ${palette.border}`,
      }}>
        <span>Tier</span>
        <span style={{ textAlign: 'right' }}>LP</span>
        <span style={{ textAlign: 'right' }}>GP</span>
        <span style={{ textAlign: 'right' }}>Allocated proceeds</span>
      </div>
      {allocations.map((a, i) => {
        const reached = a.status === 'reached';
        const incomplete = a.status === 'incomplete';
        const amountColor = reached ? prov.gray : palette.textFaint;
        return (
          <div key={`${a.label}-${i}`} data-testid="allocation-row" data-status={a.status} style={{
            display: 'grid', gridTemplateColumns: ALLOC_GRID, fontSize: 12.5, padding: '7px 0',
            borderBottom: `1px solid ${palette.hairlineRow}`, alignItems: 'center',
          }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
              <ProvenanceDot state={incomplete ? 'assumption' : 'calculated'} size={8} />
              <span style={{ color: incomplete ? prov.amber : reached ? palette.ink : palette.textMuted, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {a.displayLabel}
              </span>
              {caption(a.status)}
            </span>
            {incomplete ? dash() : cell(a.lp_amount, amountColor, 400)}
            {incomplete ? dash() : cell(a.gp_amount, amountColor, 400)}
            {incomplete ? dash() : cell(a.total_amount, amountColor, 400)}
          </div>
        );
      })}
      <div style={{
        display: 'grid', gridTemplateColumns: ALLOC_GRID, fontSize: 12.5, padding: '7px 0',
        borderBottom: `1px solid ${palette.hairlineRow}`, alignItems: 'center',
      }}>
        <span style={{ color: palette.ink, fontWeight: 700 }}>Total distributions</span>
        {cell(lpTotal, prov.black, 700)}
        {cell(gpTotal, prov.black, 700)}
        {cell(total, prov.black, 700)}
      </div>
      {reconciles && (
        <div style={{
          display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap',
          background: 'oklch(96.5% 0.03 155)', border: '1px solid oklch(88% 0.05 155)',
          borderRadius: 7, padding: '8px 12px', marginTop: 10,
        }}>
          <span style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.05em', color: 'oklch(40% 0.12 155)', textTransform: 'uppercase' }}>
            Reconciles
          </span>
          <span style={{ fontSize: 11.5, color: palette.ink, fontVariantNumeric: 'tabular-nums' }}>
            LP {money(lpTotal)} + GP {money(gpTotal)} = {money(total)} total deal distributions ✓
          </span>
        </div>
      )}
      {footnote && (
        <div style={{ fontSize: 11, color: palette.textMuted, marginTop: 9, lineHeight: 1.5 }}>{footnote}</div>
      )}
    </>
  );
}

// ─────────────────────────────────────────────────────────────────────
// Promote Waterfall — typed tiers. Structural rows (ROC / Preferred /
// Catch-Up) are derived read-only; the promote bands are the editable seed
// mapped 1:1 to the worker override indices (existing save path preserved).
// ─────────────────────────────────────────────────────────────────────
// FON-66 §2 (Sam, 9/11) — waterfall table polish.
//
//  · De-emphasise Description: it is context, not a number. The column loses
//    a third of its width to the numeric columns and drops to the faint ink,
//    so the eye lands on Hurdle / GP / LP first.
//  · The Remove control is revealed on row hover / keyboard focus and is an
//    icon with its label on `aria-label`, instead of a bordered button shouting
//    on every row.
//  · "+ Add tier" renders INSIDE the grid as a full-width dashed row under a
//    hairline, so it reads as adding a row to this table.
//
// DECLINED, deliberately — Sam's optional sixth: *"consider presenting each
// economic split together (20% GP / 80% LP)"*. Two right-aligned numeric
// columns scan down a table better than a combined string, and both halves are
// independently editable; collapsing them would cost an edit target to save a
// column. Recorded here so the decision is visible where the table is.
// FON-146 — pari passu is the waterfall convention: a tier's GP figure is the
// PROMOTE, taken off the top; the rest of the tier goes to all capital pro
// rata, the GP co-invest included. Every string that describes a tier split
// lives here so the table, its footnote and the Summary say the same thing.
export const TIER_GP_PROMOTE_HEADER = 'GP promote';
export const TIER_PRO_RATA_HEADER = 'Pro rata to capital';
export const PRO_RATA_REMAINDER = 'rest pro rata to all capital';
export const PARI_PASSU_RULE =
  'In each promote tier the GP promote comes off the top and the rest goes to all capital pro rata (pari passu), so the GP co-invest earns the same return as LP capital.';
export const TIER_SHARES_SUM_NOTE = 'The pro rata share is always 100% minus the GP promote.';
export const TIER_SPLIT_DESC = 'GP promote first, then the rest pro rata to all capital';
export const ALLOCATION_GP_COLUMN_NOTE =
  'In a promote tier the GP column is the promote plus the GP co-invest share of the rest.';
export const NEW_TIER_HINT = 'starts with no GP promote, all pro rata to capital. Set the GP promote to create one';
export const NEW_TIER_TITLE = 'New tiers start with no GP promote, all pro rata to capital. Set the GP promote to create one.';
export const NEW_TIER_NOTE_PROMPT =
  'A new tier seeds a hurdle and no GP promote (all pro rata to capital). Say why it belongs in the waterfall.';

/** The engine stamps every run with the rule it split the tiers by. A saved
 *  run without the stamp was computed before the waterfall moved to pari
 *  passu: each tier was split by class (the tier's GP figure was the GP's whole
 *  take). */
export const WATERFALL_CONVENTION_PARI_PASSU = 'pari_passu';
export const LEGACY_WATERFALL_NOTICE =
  "This run was saved before the waterfall moved to pari passu. Its figures split each tier by class. Re-run the model to apply the current rule. After a re-run each tier's GP share is read as promote paid before the split by ownership, so check the tier terms first.";
/** True when the run on screen has partnership figures that were NOT computed
 *  under the pari passu rule. Read from the engine's own stamp, never inferred
 *  from which other fields the run happens to carry. */
export function isLegacyWaterfallRun(engineComplete: boolean, convention: unknown): boolean {
  return engineComplete && convention !== WATERFALL_CONVENTION_PARI_PASSU;
}
/** Every string that names or describes a tier split. A run saved under the
 *  earlier rule keeps the earlier wording beside its figures, in the terms
 *  table too, until it is re-run: the page never describes class-split numbers
 *  in pari passu words. */
export interface WaterfallCopy {
  gpHeader: string;
  remainderHeader: string;
  prefDesc: string;
  setGp: string;
  activate: string;
  finalTier: string;
  singleTier: string;
  midTier: string;
  footRule: string;
  footKeep: string;
  footReadOnly: string;
  newTierHint: string;
  newTierTitle: string;
  newTierNotePrompt: string;
  incompleteStatus: string;
  initialSplit: (gpPct: string) => string;
  summaryIntro: string;
  allocationNote: (hasCatchUp: boolean) => string;
}
const CATCH_UP_INSIDE_PROMOTE =
  'The GP catch-up is the first tier of that promote and is counted inside the promote figure, not added to it.';
export function waterfallCopy(legacy: boolean): WaterfallCopy {
  if (legacy) {
    return {
      gpHeader: 'GP split',
      remainderHeader: 'LP split',
      prefDesc: 'LP preferred return on unreturned capital',
      setGp: 'Set split',
      activate: 'Set the hurdle and GP split to activate this tier',
      finalTier: 'All remaining proceeds above the previous hurdle',
      singleTier: 'Residual split. A single tier takes all remaining proceeds',
      midTier: 'Residual split until LP IRR reaches the hurdle',
      footRule: 'LP split is always 100% minus GP split.',
      footKeep: 'hurdles and splits.',
      footReadOnly: ' Hurdles and splits are edited on the Waterfall sub-tab.',
      newTierHint: 'starts at 100% LP / 0% GP. Set the GP split to create a promote',
      newTierTitle: 'New tiers start at 100% LP / 0% GP. Set the GP split to create a promote.',
      newTierNotePrompt: 'A new tier seeds a hurdle and a 100% LP / 0% GP split. Say why it belongs in the waterfall.',
      incompleteStatus: 'incomplete: set hurdle and split',
      initialSplit: (gpPct) => `${gpPct} GP`,
      summaryIntro: 'then the promote splits below as LP IRR clears each hurdle.',
      allocationNote: (hasCatchUp) => (hasCatchUp ? ` ${CATCH_UP_INSIDE_PROMOTE}` : ''),
    };
  }
  return {
    gpHeader: TIER_GP_PROMOTE_HEADER,
    remainderHeader: TIER_PRO_RATA_HEADER,
    prefDesc: 'Preferred return on unreturned capital, paid pro rata to all capital',
    setGp: 'Set promote',
    activate: 'Set the hurdle and GP promote to activate this tier',
    finalTier: `All remaining proceeds above the previous hurdle. ${TIER_SPLIT_DESC}`,
    singleTier: `${TIER_SPLIT_DESC}. A single tier takes all remaining proceeds`,
    midTier: `${TIER_SPLIT_DESC}, until LP IRR reaches the hurdle`,
    footRule: `${PARI_PASSU_RULE} ${TIER_SHARES_SUM_NOTE}`,
    footKeep: 'hurdles and promotes.',
    footReadOnly: ' Hurdles and promotes are edited on the Waterfall sub-tab.',
    newTierHint: NEW_TIER_HINT,
    newTierTitle: NEW_TIER_TITLE,
    newTierNotePrompt: NEW_TIER_NOTE_PROMPT,
    incompleteStatus: 'incomplete: set hurdle and GP promote',
    initialSplit: (gpPct) => `${gpPct} GP promote, ${PRO_RATA_REMAINDER}`,
    summaryIntro: `then the promote tiers below as LP IRR clears each hurdle. ${PARI_PASSU_RULE}`,
    allocationNote: (hasCatchUp) => ` ${ALLOCATION_GP_COLUMN_NOTE}${hasCatchUp ? ` ${CATCH_UP_INSIDE_PROMOTE}` : ''}`,
  };
}
const TIER_GRID = '38px minmax(180px,1.5fr) minmax(120px,1fr) 90px 90px minmax(150px,1fr)';

function PromoteWaterfall({
  copy, prefRate, carriedTierList, hasCatchUp, liveMode: liveModeProp, readOnly = false, overrides, editing, draft, setDraft, note, setNote,
  startEdit, cancelEdit, commitPct, onClearOverride,
  tierCount, tierIndices, onAddTier, onRemoveTier,
}: {
  /** The tier wording for the run on screen (see `waterfallCopy`). */
  copy: WaterfallCopy;
  /** Undefined → "—" (no override, no engine pref, no term the deal carries). */
  prefRate: number | undefined;
  /** C3 — the promote bands the deal carries (assumption_sources). */
  carriedTierList: CarriedTier[];
  hasCatchUp: boolean;
  liveMode: boolean;
  /** FON-66 (R-071) — the Summary mounts this table read-only so the waterfall
   *  is visible there without a second edit surface; hurdles and splits are
   *  edited on the Waterfall sub-tab. Same tiers, same overrides, same seed. */
  readOnly?: boolean;
  overrides: Record<string, unknown>;
  editing: string | null;
  draft: string;
  setDraft: (v: string) => void;
  startEdit: (id: string, fraction: number | null) => void;
  cancelEdit: () => void;
  note: string;
  setNote: (v: string) => void;
  commitPct: (primaryKey: string, complementKey?: string) => void;
  /** FON-66 (Sam, 2026-11-16) — drop the analyst override on these keys so the
   *  field reverts to the term the deal carries (or to "—" when it carries
   *  none). Same PATCH as a save: the key leaves `field_overrides`. */
  onClearOverride: (keys: string[]) => void;
  // FON-66 Part A — variable tier count + add/remove controls. `tierCount` is
  // the index-space bound (the +Add cap); `tierIndices` are the surviving
  // (non-tombstoned) indices actually rendered, in index order.
  tierCount: number;
  tierIndices: number[];
  onAddTier: (note: string) => void;
  onRemoveTier: (idx: number) => void;
}) {
  const { toast } = useToast();
  // Read-only mount (Summary) renders exactly the non-live look: no editors,
  // no add / remove controls. The override path is untouched.
  const liveMode = liveModeProp && !readOnly;
  // FON-74 — null: the "+ Add tier" button. A string: the justification row is
  // open and holds what the analyst has typed so far.
  const [addNote, setAddNote] = useState<string | null>(null);
  // FON-66 §2 — which promote row is hovered or keyboard-focused, so its Remove
  // control can reveal itself instead of shouting on every row. Focus counts:
  // a control that only appears on :hover is unreachable by keyboard.
  const [revealed, setRevealed] = useState<number | null>(null);
  // Structural (read-only) rows first, then the editable promote bands.
  // Names come from `STRUCTURAL_TIER_NAME` — the allocation preview shows the
  // engine's structural rows under the same ones.
  const structural: Array<{ name: string; hurdle: string; gp: string; lp: string; desc: string; dot: ValueState }> = [
    {
      name: STRUCTURAL_TIER_NAME.return_of_capital, hurdle: 'Contributed capital', gp: '—', lp: '—',
      desc: 'Contributed capital returned pro-rata before any return', dot: 'calculated',
    },
    {
      // QA round 5 (review B) — no rate until terms exist: "Preferred return", never "— preferred return".
      name: STRUCTURAL_TIER_NAME.preferred, hurdle: has(prefRate) ? `${pctv(prefRate, 0)} preferred return` : 'Preferred return', gp: '—', lp: '—',
      desc: copy.prefDesc, dot: 'calculated',
    },
  ];
  if (hasCatchUp) {
    structural.push({
      name: STRUCTURAL_TIER_NAME.catch_up, hurdle: 'Until GP catches up', gp: '100%', lp: '0%',
      desc: 'Until the GP has caught up to its promote share', dot: 'calculated',
    });
  }

  let idx = 0;
  const structuralRows = structural.map((s) => {
    idx += 1;
    return (
      <div key={s.name} style={{
        display: 'grid', gridTemplateColumns: TIER_GRID, fontSize: 12.5, padding: '8px 0',
        borderBottom: `1px solid ${palette.hairlineRow}`, alignItems: 'center',
      }}>
        <span style={{ color: palette.textMuted, fontVariantNumeric: 'tabular-nums' }}>{idx}</span>
        <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
          <ProvenanceDot state={s.dot} size={8} />
          <span style={{ color: palette.ink, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{s.name}</span>
        </span>
        <span style={{ textAlign: 'right', color: prov.gray, fontVariantNumeric: 'tabular-nums' }}>{s.hurdle}</span>
        <span style={{ textAlign: 'right', color: prov.gray, fontVariantNumeric: 'tabular-nums' }}>{s.gp}</span>
        <span style={{ textAlign: 'right', color: prov.gray, fontVariantNumeric: 'tabular-nums', paddingRight: 16 }}>{s.lp}</span>
        <span style={{ color: palette.textFaint, lineHeight: 1.4, fontSize: 11 }}>{s.desc}</span>
      </div>
    );
  });


  const visibleCount = tierIndices.length;
  // The visible stack as configured (override, else the carried term; undefined
  // when neither) — the SAME shape `allocationPreviewRows` names its rows from,
  // so this table and the allocation preview call every band by one name.
  const configuredVisible: ConfiguredTier[] = tierIndices.map((i) => {
    const gp = readOverrideNum(overrides, `partnership.waterfall.${i}.gp_split`, carriedTierList[i]?.gp ?? NaN);
    const hurdle = readOverrideNum(overrides, `partnership.waterfall.${i}.hurdle_rate`, carriedTierList[i]?.hurdle ?? NaN);
    return { hurdle: Number.isFinite(hurdle) ? hurdle : undefined, gp: Number.isFinite(gp) ? gp : undefined };
  });
  // Rows are the SURVIVING indices, numbered contiguously (`idx`) so the
  // display matches the packed stack the worker builds; `i` stays the raw
  // override index each row's edits persist under.
  const promoteRows = tierIndices.map((i, pos) => {
    idx += 1;
    const seed = carriedTierList[i]; // undefined for a tier the deal does not carry
    const gpPath = `partnership.waterfall.${i}.gp_split`;
    const hurdlePath = `partnership.waterfall.${i}.hurdle_rate`;
    // A tier's value is the analyst's override, else the worker's reference
    // band. A tier with neither (an analyst-added tier, or a band the payload
    // does not carry) renders as incomplete (NaN → "Set …"), never a
    // fabricated number, mirroring the worker (which omits an incomplete tier
    // rather than inventing one).
    const gpFrac = readOverrideNum(overrides, gpPath, seed?.gp ?? NaN);
    const hurdleFrac = readOverrideNum(overrides, hurdlePath, seed?.hurdle ?? NaN);
    const gpComplete = Number.isFinite(gpFrac);
    const hurdleComplete = Number.isFinite(hurdleFrac);
    const incomplete = !(gpComplete && hurdleComplete);
    const last = pos === visibleCount - 1;
    // FON-66 follow-up — EVERY promote tier is removable (mid-stack included),
    // as long as one survives.
    const removable = liveMode && visibleCount > 1;
    // FON-66 (Sam, 2026-11-16) — the name and the hurdle cell say the same
    // thing, on the engine's semantics: a band's split runs UNTIL the LP IRR
    // reaches its hurdle, and the top band of a multi-tier stack is open-ended
    // above the PREVIOUS hurdle (the worker labels it "Tier N (>prev%)"; its
    // own entered hurdle is not a cap). A one-tier stack reads "to 12%" /
    // "Until 12%" — it used to read "above 12%" next to "Until 12%".
    const prevIdx = pos > 0 ? tierIndices[pos - 1] : undefined;
    const prevHurdleFrac = prevIdx == null
      ? undefined
      : readOverrideNum(overrides, `partnership.waterfall.${prevIdx}.hurdle_rate`, carriedTierList[prevIdx]?.hurdle ?? NaN);
    const openEnded = last && pos > 0 && Number.isFinite(prevHurdleFrac);
    // One naming function with the allocation preview (`promoteRowName`).
    const name = promoteRowName(configuredVisible, pos);
    const hurdleOverridden = overrides[hurdlePath] != null;
    const splitOverridden = overrides[gpPath] != null || overrides[`partnership.waterfall.${i}.lp_split`] != null;
    const hurdleId = `t${i}-h`;
    const splitId = `t${i}-s`;
    return (
      <div
        key={`promote-${i}`}
        onMouseEnter={() => setRevealed(i)}
        onMouseLeave={() => setRevealed((cur) => (cur === i ? null : cur))}
        onFocus={() => setRevealed(i)}
        onBlur={() => setRevealed((cur) => (cur === i ? null : cur))}
        style={{
          display: 'grid', gridTemplateColumns: TIER_GRID, fontSize: 12.5, padding: '8px 0',
          borderBottom: `1px solid ${palette.hairlineRow}`, alignItems: 'center',
        }}
      >
        <span style={{ color: palette.textMuted, fontVariantNumeric: 'tabular-nums' }}>{idx}</span>
        <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
          <ProvenanceDot state="assumption" size={8} />
          <span style={{ color: incomplete ? prov.amber : palette.ink, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</span>
        </span>
        {/* Hurdle (editable) */}
        <span style={{ display: 'flex', justifyContent: 'flex-end' }}>
          {editing === hurdleId ? (
            <InlineEditor
              draft={draft} width={66}
              onDraft={setDraft}
              onCommit={() => commitPct(hurdlePath)}
              onCancel={cancelEdit}
              onClear={hurdleOverridden ? () => onClearOverride([hurdlePath]) : undefined}
              requireNote={requiresNote(hurdlePath)}
              note={note}
              onNote={setNote}
            />
          ) : (
            <span
              onClick={liveMode ? () => startEdit(hurdleId, hurdleComplete ? hurdleFrac : null) : undefined}
              style={{
                textAlign: 'right', color: !hurdleComplete ? prov.amber : liveMode ? prov.blue : prov.gray,
                textDecoration: liveMode ? 'underline dotted' : undefined,
                cursor: liveMode ? 'pointer' : 'default', fontVariantNumeric: 'tabular-nums',
              }}
            >
              {hurdleComplete ? promoteTierHurdleCell(hurdleFrac, visibleCount === 1) : 'Set hurdle'}
            </span>
          )}
        </span>
        {/* GP split (editable) */}
        <span style={{ display: 'flex', justifyContent: 'flex-end' }}>
          {editing === splitId ? (
            <InlineEditor
              draft={draft} width={56}
              onDraft={setDraft}
              onCommit={() => commitPct(gpPath, `partnership.waterfall.${i}.lp_split`)}
              onCancel={cancelEdit}
              onClear={splitOverridden ? () => onClearOverride([gpPath, `partnership.waterfall.${i}.lp_split`]) : undefined}
              requireNote={requiresNote(gpPath)}
              note={note}
              onNote={setNote}
            />
          ) : (
            <span
              onClick={liveMode ? () => startEdit(splitId, gpComplete ? gpFrac : null) : undefined}
              style={{
                textAlign: 'right', color: !gpComplete ? prov.amber : liveMode ? prov.blue : prov.gray,
                textDecoration: liveMode ? 'underline dotted' : undefined,
                cursor: liveMode ? 'pointer' : 'default', fontVariantNumeric: 'tabular-nums',
              }}
            >
              {gpComplete ? fmtPct(gpFrac, 0) : copy.setGp}
            </span>
          )}
        </span>
        <span style={{ textAlign: 'right', color: prov.gray, fontVariantNumeric: 'tabular-nums', paddingRight: 16 }}>
          {gpComplete ? fmtPct(1 - gpFrac, 0) : '—'}
        </span>
        <span style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, minWidth: 0 }}>
          <span style={{ color: incomplete ? prov.amber : palette.textFaint, lineHeight: 1.4, fontSize: 11, minWidth: 0 }}>
            {incomplete
              ? copy.activate
              : openEnded
                ? copy.finalTier
                : last
                  ? copy.singleTier
                  : copy.midTier}
          </span>
          {removable && (
            <button
              onClick={() => onRemoveTier(i)}
              aria-label={`Remove promote tier ${pos + 1}`}
              title="Remove this tier — the other tiers keep their own hurdles and splits"
              // FON-66 §2 — revealed on row hover / focus. It stays in the DOM
              // and in the tab order at all times, so the keyboard and the
              // screen reader never lose it; only the ink comes and goes.
              style={{
                flexShrink: 0, background: 'transparent', border: 'none', padding: 3,
                borderRadius: radius.control, color: palette.textMuted, cursor: 'pointer',
                display: 'inline-flex', alignItems: 'center', lineHeight: 1,
                opacity: revealed === i ? 1 : 0,
                transition: 'opacity 120ms ease-out',
              }}
            >
              <Trash2 size={13} aria-hidden="true" />
            </button>
          )}
        </span>
      </div>
    );
  });

  return (
    <>
      <div style={{
        display: 'grid', gridTemplateColumns: TIER_GRID, fontSize: 10, fontWeight: 700,
        letterSpacing: '.05em', color: palette.textFaint, textTransform: 'uppercase',
        paddingBottom: 7, borderBottom: `1px solid ${palette.border}`,
      }}>
        <span>Tier</span>
        <span>Name</span>
        <span style={{ textAlign: 'right' }}>Hurdle</span>
        <span style={{ textAlign: 'right' }}>{copy.gpHeader}</span>
        <span style={{ textAlign: 'right', paddingRight: 16 }}>{copy.remainderHeader}</span>
        <span style={{ fontWeight: 600, opacity: 0.7 }}>Description</span>
      </div>
      {structuralRows}
      {promoteRows}
      {/* FON-66 §2 — the add affordance is a ROW of this table, not a button
          parked beneath it: full width across the same grid, under the same
          hairline every tier row carries. */}
      {liveMode && addNote !== null && (
        <div style={{
          display: 'grid', gridTemplateColumns: TIER_GRID,
          borderTop: `1px solid ${palette.border}`, padding: '10px 0',
        }}>
          <span />
          <span style={{ gridColumn: '2 / -1', display: 'flex', alignItems: 'flex-start', gap: 10, flexWrap: 'wrap' }}>
            <InlineEditControls
              onSave={() => {
                if (!addNote.trim()) { toast(NOTE_REQUIRED_MESSAGE, { type: 'error' }); return; }
                onAddTier(addNote);
                setAddNote(null);
              }}
              onCancel={() => setAddNote(null)}
              saveLabel="Add tier"
              saveTestId="add-tier-save"
              note={addNote}
              onNote={setAddNote}
              noteTestId="add-tier-note"
            />
            <span style={{ fontSize: 11, color: palette.textMuted, maxWidth: 320, lineHeight: 1.45 }}>
              {copy.newTierNotePrompt}
            </span>
          </span>
        </div>
      )}
      {liveMode && addNote === null && (
        <button
          type="button"
          onClick={() => setAddNote('')}
          disabled={tierCount >= MAX_TIERS}
          title={tierCount >= MAX_TIERS
            ? `Maximum ${MAX_TIERS} tiers`
            : copy.newTierTitle}
          style={{
            display: 'grid', gridTemplateColumns: TIER_GRID, width: '100%', textAlign: 'left',
            alignItems: 'center', gap: 0, padding: '9px 0', fontFamily: 'inherit',
            background: 'transparent', borderTop: `1px solid ${palette.border}`,
            borderLeft: 'none', borderRight: 'none',
            borderBottom: `1px dashed ${tierCount >= MAX_TIERS ? palette.border : palette.linkBlue}`,
            color: tierCount >= MAX_TIERS ? palette.textMuted : palette.linkBlue,
            cursor: tierCount >= MAX_TIERS ? 'default' : 'pointer',
            opacity: tierCount >= MAX_TIERS ? 0.55 : 1,
          }}
        >
          <span style={{ display: 'inline-flex', justifyContent: 'center', alignItems: 'center' }}>
            <Plus size={13} aria-hidden="true" />
          </span>
          <span style={{ gridColumn: '2 / -1', fontSize: 11.5, fontWeight: 600 }}>
            Add tier
            <span style={{ fontWeight: 400, color: palette.textMuted, marginLeft: 8 }}>
              {tierCount >= MAX_TIERS
                ? `Maximum ${MAX_TIERS} tiers`
                : copy.newTierHint}
            </span>
          </span>
        </button>
      )}
      <div style={{ fontSize: 11, color: palette.textMuted, marginTop: 9, lineHeight: 1.5 }}>
        {copy.footRule} Hurdles are LP IRR thresholds between tiers; the final tier takes
        everything left above the tier below it, so on a single-tier stack that tier takes all residual above the
        preferred return and its hurdle has no effect. Any tier can be removed; the remaining tiers keep their own
        {copy.footKeep}
        {readOnly
          ? copy.footReadOnly
          : !liveMode && ' Waterfall editing is available on live deals.'}
      </div>
    </>
  );
}

// ─────────────────────────────────────────────────────────────────────
// Partner Cash Flows — navy statement grid (contributions vs distributions).
// Grounded entirely in the partnership engine's own series; the deal
// operating/exit split is intentionally omitted (needs the Returns/Cash Flow
// series threaded in — flagged, not fabricated).
// ─────────────────────────────────────────────────────────────────────
/**
 * The row of the partner yearly series the sale lands in: the engine's
 * `exit_year` (1-based, clamped to the series) when the run published it,
 * else the last row that carries cash — never blindly the last row, which on
 * a monthly run with an off-cycle exit is a zero year after the sale.
 * `undefined` when the two series are missing or disagree in length.
 */
export function partnerExitIndex(
  gpFlows: number[] | undefined,
  lpFlows: number[] | undefined,
  exitYear: number | null | undefined,
): number | undefined {
  if (!Array.isArray(gpFlows) || !Array.isArray(lpFlows)) return undefined;
  if (gpFlows.length === 0 || gpFlows.length !== lpFlows.length) return undefined;
  const last = gpFlows.length - 1;
  if (typeof exitYear === 'number' && Number.isFinite(exitYear) && exitYear >= 1) {
    return Math.min(Math.round(exitYear) - 1, last);
  }
  for (let i = last; i >= 0; i -= 1) {
    if ((gpFlows[i] ?? 0) !== 0 || (lpFlows[i] ?? 0) !== 0) return i;
  }
  return last;
}

function PartnerCashFlows({
  gpEquity, lpEquity, gpInitialEquity, lpInitialEquity, gpFlows, lpFlows, gross, netOnlyNote, exitIndex, markExitRow, scheduleEnding, gpDist, lpDist, totalDist, emptyMessage,
}: {
  /** FON-131 — the engine's gross streams (see `partnerGrossStreams`). When
   *  present the contribution and distribution columns print them, so a year
   *  with both a distribution and a call shows both. Undefined → the columns
   *  split the net stream by sign, as before. */
  gross?: PartnerGrossStreams;
  /** Printed under the table when the columns are the net figures of a
   *  complete run that predates the gross streams. */
  netOnlyNote?: string;
  /** Empty-state copy by engine state — Skipped, queued / running, failed,
   *  envelope loading or unreadable; see `emptyTableCopy` in the parent. */
  emptyMessage?: string;
  /** Total contributed (close draw + every additional draw) — the Total row. */
  gpEquity: number | undefined;
  lpEquity: number | undefined;
  /** The close draw only — the Close row (FON-67: additional draws are dated
   *  in the year they are called, below). */
  gpInitialEquity: number | undefined;
  lpInitialEquity: number | undefined;
  gpFlows: number[] | undefined;
  lpFlows: number[] | undefined;
  /** Row index of the sale year (see `partnerExitIndex`); the "/ Exit" row,
   *  and the year the header note and footnote name — an off-cycle exit
   *  lands before the hold, so neither string reads `holdYears` (review
   *  2026-11-29, fourth pass). */
  exitIndex: number | undefined;
  /** False when the published exit year lies beyond the rows: no row is the
   *  sale, so none is marked "/ Exit". */
  markExitRow: boolean;
  /** The footnote's closing sentence, computed beside the header note in the
   *  parent so the two can never name different years. */
  scheduleEnding: string;
  gpDist: number | undefined;
  lpDist: number | undefined;
  totalDist: number | undefined;
}) {
  const usable = partnerFlowsAreUsable(gpFlows, lpFlows);

  if (!usable) {
    return (
      <div style={{ fontSize: 12.5, color: palette.textMuted, padding: '14px 18px' }}>
        {emptyMessage ?? 'Run the Partnership engine to populate partner cash flows.'}
      </div>
    );
  }

  const columns = ['Total deal cash flow', 'GP contribution', 'LP contribution', 'GP distribution', 'LP distribution'];
  const dash = { text: '—', color: palette.textFaint };

  const rows = [
    {
      label: 'Close', bg: palette.surfaceTint,
      cells: [
        dash,
        { text: money(gpInitialEquity), color: prov.blue },
        { text: money(lpInitialEquity), color: prov.blue },
        dash, dash,
      ],
    },
    ...gpFlows!.map((gp, i) => {
      const lp = lpFlows![i] ?? 0;
      const isExit = markExitRow && i === (exitIndex ?? gpFlows!.length - 1);
      // FON-67 (D3) — a negative partner flow is a dated pro-rata capital call
      // (the engine funds a deficit period that way). It belongs in the
      // contribution column, never rendered as a negative distribution.
      const gpDraw = gp < 0;
      const lpDraw = lp < 0;
      const label = isExit ? `Year ${i + 1} / Exit` : `Year ${i + 1}`;
      if (gross) {
        // FON-131 — the engine's gross figures: a year with a distribution AND
        // a call prints both. A year that is only a call keeps the dash in its
        // distribution column (nothing was distributed), as before.
        const contribution = (v: number) => (v > 0 ? { text: money(v), color: prov.blue } : dash);
        const distribution = (out: number, paidIn: number) =>
          (out === 0 && paidIn > 0 ? dash : { text: money(out), color: prov.gray });
        return {
          label,
          bg: 'transparent',
          cells: [
            { text: money(gp + lp), color: prov.gray },
            contribution(gross.gpIn[i]),
            contribution(gross.lpIn[i]),
            distribution(gross.gpOut[i], gross.gpIn[i]),
            distribution(gross.lpOut[i], gross.lpIn[i]),
          ],
        };
      }
      return {
        label,
        bg: 'transparent',
        cells: [
          { text: money(gp + lp), color: prov.gray },
          gpDraw ? { text: money(-gp), color: prov.blue } : dash,
          lpDraw ? { text: money(-lp), color: prov.blue } : dash,
          gpDraw ? dash : { text: money(gp), color: prov.gray },
          lpDraw ? dash : { text: money(lp), color: prov.gray },
        ],
      };
    }),
    {
      label: 'Total', bg: palette.surfaceTint, total: true,
      cells: [
        { text: money(totalDist), color: prov.black },
        { text: money(gpEquity), color: prov.black },
        { text: money(lpEquity), color: prov.black },
        { text: money(gpDist), color: prov.black },
        { text: money(lpDist), color: prov.black },
      ],
    },
  ];

  return (
    <StatementTable
      columns={columns}
      lineItemHeader="Period"
      showDots={false}
      gridTemplateColumns={`100px repeat(${columns.length}, minmax(122px,1fr))`}
      rows={rows.map((r) => ({
        label: r.label,
        total: (r as { total?: boolean }).total,
        bg: r.bg,
        cells: r.cells.map((c) => ({ text: c.text, color: c.color })),
      }))}
      footnote={`Contributions and distributions are shown separately. A contribution is never a negative distribution. A deficit period is funded as a dated pro-rata GP/LP capital call (the preferred return accrues on it). ${scheduleEnding}${netOnlyNote ? ` ${netOnlyNote}` : ''}`}
    />
  );
}

// ─────────────────────────────────────────────────────────────────────
// Reconciliation card — label / value list (no dots), bold totals.
// ─────────────────────────────────────────────────────────────────────
function ReconCard({
  title, note, rows,
}: {
  title: string;
  /** Footer sentence; omitted when there is nothing true to say (walk-fix 3). */
  note?: string;
  rows: { label: string; value: ReactNode; total?: boolean; muted?: boolean; note?: string }[];
}) {
  return (
    <SectionCard title={title}>
      {rows.map((r) => (
        <div key={r.label} style={{
          display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '2px 12px',
          fontSize: 13, padding: '7px 0', borderBottom: `1px solid ${palette.hairlineRow}`,
        }}>
          <span style={{ color: r.total ? palette.ink : palette.textSecondary, fontWeight: r.total ? 700 : 400 }}>
            {r.label}
          </span>
          <span style={{
            color: r.total ? prov.black : r.muted ? prov.muted : prov.gray,
            fontWeight: r.total ? 700 : 400, fontVariantNumeric: 'tabular-nums',
          }}>
            {r.value}
          </span>
          {r.note && (
            <div style={{ flexBasis: '100%', fontSize: 11, color: palette.textMuted, lineHeight: 1.45 }}>{r.note}</div>
          )}
        </div>
      ))}
      {note && <div style={{ fontSize: 11, color: palette.textMuted, marginTop: 9, lineHeight: 1.5 }}>{note}</div>}
    </SectionCard>
  );
}
