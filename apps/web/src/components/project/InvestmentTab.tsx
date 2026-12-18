'use client';
import {
  useState,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { useParams } from 'next/navigation';
import { useSubTab } from '@/lib/hooks/useSubTab';
import { Briefcase, Pencil } from 'lucide-react';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { useToast } from '@/components/ui/Toast';
import EngineHeader from './EngineHeader';
import EngineRightRail from './EngineRightRail';
import EngineRunHistory from './EngineRunHistory';
import WhatJustHappened from './WhatJustHappened';
import { openLineage } from './LineageDrawer';
import { renovationBasis, type RenovationBasis } from '@/lib/renovationBasis';
import { displacementStatusLine, useDisplacementStatus } from '@/lib/hooks/useDisplacementStatus';
import CapexPlanPanel, { DEFAULT_CAPEX_PLAN, type CapexPlanState } from './CapexPlanPanel';
import HistoricalBaselinePanel from './HistoricalBaselinePanel';
import { useHistoricalBaseline } from '@/lib/hooks/useHistoricalBaseline';
import { fmtCurrency, fmtPct, fmtMillions, cn } from '@/lib/format';
import { TAB_LABEL } from '@/lib/projectTabs';
import { getEngineField, useEngineOutputs } from '@/lib/hooks/useEngineOutputs';
import {
  noiBeforeReserve,
  stabilizedYearBlock,
  stabilizationAnchorCaption,
  stabilizationAnchorFallbackNote,
  NOI_BEFORE_RESERVE_DEFINITION,
} from '@/lib/engines/noi';
import { useDeal } from '@/lib/hooks/useDeal';
import { useEngineRun } from '@/lib/hooks/useEngineRun';
import { useTraceGraph } from '@/lib/hooks/useValueTrace';
import { IntroCard } from '@/components/help/IntroCard';
import { Refused, useRefusal, REFUSAL_GLYPH } from '@/components/help/Refused';
import { useProvenanceRefresh, useSource } from '@/lib/hooks/useDealProvenance';
import { HOLD_DEAL_TYPE_DEFAULT_EXPLANATION, holdDefaultBadge } from '@/lib/engines/returns';
import { sourceKind, sourceLabel } from '@/lib/provenance';
import { AssumptionBadge } from '@/components/help/AssumptionBadge';
import RenovationBudgetSources from './RenovationBudgetSources';
import PurchasePriceField, { type PurchasePriceRunner } from './PurchasePriceField';
import CloseDateField, { closeDatePatch } from './CloseDateField';
import { useDocuments } from '@/lib/hooks/useDocuments';
import { ENTRY_CAP_SUB, IN_PLACE_CAP_LABEL, IN_PLACE_CAP_MISSING, IN_PLACE_CAP_SUB, NOT_YET_OPEN, ON_EARLIER_RUN, ON_UNDISPLACED_YEAR_ONE, closedAtEntry, entryCapFallbackSub, entryCapLabel, entryCapRefusalDefinition, entryCapFormulaLine, entryNoiRowNote, inPlaceCap, missingIdentityInputs, resolvePurchasePrice } from '@/lib/purchasePrice';
import RenovationDisplacementSchedule, {
  RENOVATION_SCHEDULE_KEY,
  parseRenovationSchedule,
} from './RenovationDisplacementSchedule';
import type { RenovationDisplacementPeriod } from '@/lib/api';
import {
  KpiTile,
  SectionCard,
  SubTabNav,
  ProvenanceDot,
  palette,
  prov,
  useInlineEdit,
  InlineEditControls,
  inlineEditInputStyle,
} from '@/components/design';
import EntryNoiDisclosure from '@/components/project/EntryNoiDisclosure';
import type { FieldUnit } from '@/lib/fieldValue';
import {
  applyOverridePatch,
  noteOf,
  patchRequiresNote,
  requiresNote,
  NOTE_REQUIRED_MESSAGE,
} from '@/lib/overrideNote';
import {
  api,
  isWorkerConnected,
  workerErrorMessage,
  type TimelineResponse,
  type ValueState,
  type ExitNoiBasis,
  type ExitNoiBasisChoice,
  type CompCapRateRange,
  type EngineOutputResponse,
} from '@/lib/api';

// Expense engine year shape — mirrors apps/worker/app/engines/expense.py.
// Only the fields we read on the Investment tab are typed here. Both NOI
// bases are carried: `noi_institutional` is NOI BEFORE the FF&E reserve (the
// headline / entry-cap figure), `noi` is Cash NOI after it. Pre-upgrade rows
// persist `noi_institutional: null` — see lib/engines/noi.ts.
interface ExpenseYearLite { year: number; noi: number; noi_institutional?: number | null }
// Revenue engine year shape - only the fields the capex panel reads.
interface RevenueYearLite { year: number; total_revenue: number }

// FON-59 #4 — the sub-tab *id* is the URL slug (`?tab=investment&sub=…`); the
// label is display only. FON-66 / FON-67 §1: `sources-and-uses` is the deep-link
// target for every "→ Investment" link that cites the equity requirement.
const SUB_TABS = [
  { id: 'deal-summary', label: 'Deal Summary' },
  { id: 'sources-and-uses', label: 'Sources & Uses' },
  { id: 'timeline', label: 'Timeline' },
] as const;
type SubTab = (typeof SUB_TABS)[number]['id'];
const SUB_TAB_IDS = SUB_TABS.map((t) => t.id) as readonly SubTab[];

const SUB_CAPTION: Record<SubTab, string> = {
  'deal-summary': 'The assumptions that define the transaction',
  'sources-and-uses': 'Capital required, and where it comes from',
  timeline: 'Key dates from acquisition through exit',
};

// ─── Canonical value vocabulary (design/canonical/Investment Tab.dc.html) ──────
// doc → document sourced · linked → owned by another engine · input → editable
// assumption · calc → calculated by Fondok · awaiting → not yet available.
type ValueKind = 'doc' | 'linked' | 'input' | 'calc' | 'awaiting';

/** Row value color — mirrors the canonical `colorFor()` (BLUE/GREEN/GRAY/BLACK/MUTED). */
function valueColor(kind: ValueKind, bold: boolean, overridden: boolean): string {
  if (overridden) return prov.blue;
  if (bold) return prov.black;
  if (kind === 'input') return prov.blue;
  if (kind === 'linked' || kind === 'doc') return prov.green;
  if (kind === 'awaiting') return prov.muted;
  return prov.gray;
}

/** Provenance dot state — real /provenance `state` wins, else the canonical kind. */
function kindToState(kind: ValueKind): ValueState {
  switch (kind) {
    case 'doc': return 'document_sourced';
    case 'linked': return 'linked';
    case 'input': return 'assumption';
    case 'awaiting': return 'awaiting_data';
    default: return 'calculated';
  }
}

/**
 * The scalar behind a `field_overrides` entry — `{value, note}` (FON-74) or a
 * legacy bare value. Same helper `DebtTab` carries; an Investment row that
 * reads an override back must not render the envelope.
 */
function overrideScalar(overrides: Record<string, unknown>, key: string): unknown {
  const raw = overrides[key];
  return raw && typeof raw === 'object' && 'value' in raw
    ? (raw as { value: unknown }).value
    : raw;
}

// ─── FON-44 (R-059) Exit NOI basis selector ─────────────────────────────
const EXIT_NOI_BASIS_OPTIONS: { value: ExitNoiBasisChoice; label: string }[] = [
  { value: 'forward_12m', label: 'Forward 12-month (default)' },
  { value: 'stabilized', label: 'Stabilized NOI' },
  // FON-118 / FON-44 §3.1 — the exit year's own Cash NOI, not grown.
  { value: 'sale_year', label: 'Sale-year NOI (not grown)' },
];

/** The selectable basis a stored / echoed value names, or null. */
function asBasisChoice(v: unknown): ExitNoiBasisChoice | null {
  return v === 'forward_12m' || v === 'stabilized' || v === 'sale_year' ? v : null;
}

function ExitNoiBasisSelect({
  value,
  editable,
  onChange,
}: {
  value: ExitNoiBasisChoice;
  editable: boolean;
  onChange: (v: ExitNoiBasisChoice) => void;
}) {
  return (
    <select
      data-testid="exit-noi-basis"
      aria-label="Exit NOI basis"
      value={value}
      disabled={!editable}
      onChange={(e) => {
        const next = asBasisChoice(e.target.value);
        if (next && next !== value) onChange(next);
      }}
      style={{
        fontSize: 12, fontFamily: 'inherit', color: palette.ink,
        border: `1px solid ${palette.border}`, borderRadius: 6, padding: '3px 6px',
        background: '#fff', cursor: editable ? 'pointer' : 'default',
      }}
    >
      {EXIT_NOI_BASIS_OPTIONS.map((o) => (
        <option key={o.value} value={o.value}>{o.label}</option>
      ))}
    </select>
  );
}

/** E-020 — the Entry Cap Rate row's comps hint. `undefined` (not loaded)
 *  renders nothing; `null` (fewer than two disclosed cap rates) says so. */
export function compCapRangeHint(r: CompCapRateRange | null | undefined): string | undefined {
  if (r === undefined) return undefined;
  if (r === null || r.n < 2) return 'Comps range: no comparable cap rates extracted';
  return `Comps range: ${r.low_pct.toFixed(1)}%–${r.high_pct.toFixed(1)}% (median ${r.median_pct.toFixed(1)}%, ${r.n} deals)`;
}

interface RowDef {
  id: string;
  label: string;
  kind: ValueKind;
  value: ReactNode;          // formatted display, or a custom editor node
  state: ValueState;         // resolved provenance state (drives the dot)
  bold?: boolean;
  overridden?: boolean;
  note?: string;
  /**
   * E-021 (FON-44) — a "Basis · …" line under the value stating, from
   * recorded data only, what the number is based on. Rendered below `note`.
   */
  basis?: ReactNode;
  link?: { label: string; tab: string };
  /**
   * Phase 4.4 — the canonical assumption key whose refusal explains this
   * row's dash. Set it ONLY where the dash is attributable to exactly one
   * key the worker tags in ``assumption_sources.reasons``; a row without it
   * (or whose value is not the bare glyph) renders as it always has.
   */
  reasonKey?: string;
}

export default function InvestmentTab() {
  // `?tab=investment&sub=<slug>` — one convention, deep-linkable.
  const { sub: tab, setSub: setTab } = useSubTab(SUB_TAB_IDS, 'deal-summary');
  const params = useParams();
  const dealId = (params?.id as string | undefined) ?? '';
  const { toast } = useToast();
  const { outputs, previous } = useEngineOutputs(dealId);
  const { deal, refresh: refreshDeal } = useDeal(dealId);
  const { baseline: historicalBaseline } = useHistoricalBaseline(dealId);
  const [computing, setComputing] = useState(false);
  const [runToken, setRunToken] = useState<number | null>(null);

  // Computed-value provenance graphs — dots read the real /provenance `state`
  // for capital / returns outputs, falling back to the canonical semantic kind.
  const capitalTrace = useTraceGraph('capital');
  const returnsTrace = useTraceGraph('returns');
  // E-021 (FON-44) — where the renovation budget came from, off the deal's
  // provenance map (`assumption_sources`). Resolved here, above the
  // engine-unavailable early return, so the hook order is stable.
  const renoSource = useSource('renovation_budget');
  // FON-44 §3.2 — the hold the deal type set is a labelled default until the
  // analyst confirms or overrides it (pattern: STABILIZATION_DEFAULT_BADGE).
  const holdDealTypeBadge = holdDefaultBadge(useSource('hold_years')?.source);
  // FON-89 — the worker's Year-1 displacement verdict (on / off and why),
  // printed verbatim under the Renovation Budget basis. Null until the
  // provenance payload lands or on a worker that does not emit it. Its
  // percentages also feed the two explicit displacement inputs below — the
  // only way Year 1 is displaced (Sam, 2026-10-15: never from the budget).
  const displacementStatus = useDisplacementStatus();
  const displacementLine = displacementStatusLine(displacementStatus);
  // E-020 — "Comps range" hint on the Entry Cap Rate row, from the deal's
  // extracted transaction comps that disclose a cap rate (worker-computed).
  // `undefined` = not loaded / unavailable → no hint at all.
  const [compCapRange, setCompCapRange] = useState<CompCapRateRange | null | undefined>(undefined);
  useEffect(() => {
    if (!isWorkerConnected() || !dealId || /^\d+$/.test(dealId)) return;
    const ctrl = new AbortController();
    // Promise-wrapped so a synchronous throw (no `market` client) is swallowed
    // like a network error — the hint is advisory and never blocks the tab.
    Promise.resolve()
      .then(() => api.market.transactionComps(dealId, ctrl.signal))
      .then((res) => {
        if (ctrl.signal.aborted || !res) return;
        // A worker that predates E-020 omits the key — show no hint rather
        // than a false "none extracted".
        if ('cap_rate_range' in res) setCompCapRange(res.cap_rate_range ?? null);
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [dealId]);
  const tracedState = useCallback(
    (engine: 'capital' | 'returns', path: string): ValueState | null => {
      const g = engine === 'capital' ? capitalTrace : returnsTrace;
      return g?.get(path)?.state ?? null;
    },
    [capitalTrace, returnsTrace],
  );

  // ─── Editable transaction assumptions (canonical path) ────────────────
  // Edits PATCH field_overrides and kick a debounced run-all so the downstream
  // Debt / Cash Flow / Returns engines re-derive. This is the SAME path Deal
  // Summary already used — never the local assumptions store (Move-2 step 4).
  const isMockIdInv = /^\d+$/.test(dealId);
  const liveMode = isWorkerConnected() && !isMockIdInv;
  // Memoised on the deal row's own object so the save callbacks below keep a
  // stable identity between renders that did not change the overrides.
  const dealFieldOverrides = deal?.field_overrides;
  const invOverrides = useMemo(
    () => (dealFieldOverrides ?? {}) as Record<string, unknown>,
    [dealFieldOverrides],
  );
  const invRun = useEngineRun(liveMode ? dealId : '', 'returns', { runMode: 'all' });
  // In flight from the kickoff until the poll reaches a terminal state —
  // `run()` itself resolves right after the kickoff.
  const runInFlight = invRun.status === 'running' || invRun.activeRunId != null;
  const invRerunRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // A save schedules a run-all 1.2s later. Cancel it on unmount: a tab the
  // analyst has already left must not kick a model run out of a timer nobody
  // owns any more.
  //
  // Found twice, independently, on the same afternoon — once as a leaked timer
  // firing into the next test file's assertions, once while adding the IC memo
  // tests alongside it. Both times the symptom was a test; both times the leak
  // was real. OverviewTab has carried this cleanup since it was written; the
  // two newer tabs copied the scheduling without it.
  useEffect(() => () => { if (invRerunRef.current) clearTimeout(invRerunRef.current); }, []);
  // FON-74 — every Investment assumption is an engine input, so the save
  // carries the analyst's justification and writes the `{value, note}` envelope
  // the API demands. Refused here as well as server-side so the analyst gets
  // the message rather than a 422.
  const onSaveAssumption = useCallback(
    async (key: string, value: number, note = '') => {
      if (!liveMode) {
        toast('This sample deal is read-only.', { type: 'info' });
        return;
      }
      const patch = { [key]: value };
      if (!note.trim() && patchRequiresNote(patch)) {
        toast(NOTE_REQUIRED_MESSAGE, { type: 'error' });
        return;
      }
      const next = applyOverridePatch(invOverrides, patch, note);
      try {
        await api.deals.update(dealId, { field_overrides: next });
        toast('Saved — re-running the model…', { type: 'success' });
        void refreshDeal?.();
        if (invRerunRef.current) clearTimeout(invRerunRef.current);
        invRerunRef.current = setTimeout(() => { void invRun.run(); }, 1200);
      } catch (err) {

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
      }
    },
    [invOverrides, dealId, liveMode, toast, refreshDeal, invRun],
  );

  // Sam, 2026-10-15 — the explicit renovation displacement schedule (periods
  // in months from close × rooms offline × rate discount). ONE override key,
  // ONE note (an engine input, so the FON-74 rule applies); `null` clears it,
  // a revert to source that needs no note. The worker's loader routes the
  // list straight to the revenue engine, which then applies the schedule
  // INSTEAD of the scalar Y1 percentages — never on top of them.
  const onSaveSchedule = useCallback(
    async (periods: RenovationDisplacementPeriod[] | null, note = '') => {
      if (!liveMode) {
        toast('This sample deal is read-only.', { type: 'info' });
        return;
      }
      const patch = { [RENOVATION_SCHEDULE_KEY]: periods };
      if (periods !== null && !note.trim() && patchRequiresNote(patch)) {
        toast(NOTE_REQUIRED_MESSAGE, { type: 'error' });
        return;
      }
      const next = applyOverridePatch(invOverrides, patch, note);
      try {
        await api.deals.update(dealId, { field_overrides: next });
        toast(periods === null ? 'Schedule cleared — re-running the model…' : 'Saved — re-running the model…', { type: 'success' });
        void refreshDeal?.();
        if (invRerunRef.current) clearTimeout(invRerunRef.current);
        invRerunRef.current = setTimeout(() => { void invRun.run(); }, 1200);
      } catch (err) {

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
      }
    },
    [invOverrides, dealId, liveMode, toast, refreshDeal, invRun],
  );
  const savedSchedule = useMemo(
    () => parseRenovationSchedule(invOverrides[RENOVATION_SCHEDULE_KEY]),
    [invOverrides],
  );

  // FON-101 — "Use this" on the Renovation budget sources disclosure: the
  // analyst picks a candidate (a PIP / CapEx document's figure or the OM's)
  // and it is written as the `renovation_budget` override WITH the note the
  // disclosure prefilled ("Selected <doc> dated <date>") — the same canonical
  // PATCH + debounced run-all as every other Investment assumption. An
  // override equal to the latest PIP keeps that document's badge (FON-65).
  const onUseRenovationCandidate = useCallback(
    (valueUsd: number, note: string) => onSaveAssumption('renovation_budget', valueUsd, note),
    [onSaveAssumption],
  );

  // FON-44 (R-059) — the Exit NOI BASIS (forward 12-month vs stabilized). A
  // basis choice, not a number, so it saves with no justification note
  // (`exit_noi_basis` is note-exempt), through the same PATCH + debounced
  // run-all as every other exit assumption. `pendingExitBasis` shows the pick
  // optimistically until the deal refetch carries it; a failed save drops it.
  const [pendingExitBasis, setPendingExitBasis] = useState<ExitNoiBasisChoice | null>(null);
  const onSaveExitNoiBasis = useCallback(
    async (choice: ExitNoiBasisChoice) => {
      if (!liveMode) {
        toast('This sample deal is read-only.', { type: 'info' });
        return;
      }
      setPendingExitBasis(choice);
      const next = applyOverridePatch(invOverrides, { exit_noi_basis: choice }, '');
      try {
        await api.deals.update(dealId, { field_overrides: next });
        toast('Saved — re-running the model…', { type: 'success' });
        void refreshDeal?.();
        if (invRerunRef.current) clearTimeout(invRerunRef.current);
        invRerunRef.current = setTimeout(() => { void invRun.run(); }, 1200);
      } catch (err) {
        setPendingExitBasis(null);

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
      }
    },
    [invOverrides, dealId, liveMode, toast, refreshDeal, invRun],
  );

  // Dated transaction timeline (FON-71). Refetched after a save or a run.
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const refreshTimeline = useCallback(() => {
    if (!liveMode) { setTimeline(null); return; }
    const ac = new AbortController();
    api.engines.timeline(dealId, ac.signal)
      .then(setTimeline)
      .catch(() => { /* best-effort; tab shows pending rows */ });
    return () => ac.abort();
  }, [dealId, liveMode]);
  useEffect(() => { refreshTimeline(); }, [refreshTimeline, runToken]);

  // Acquisition close date drives every timeline date. It feeds no engine, so
  // we save it and just refetch the timeline — no full model re-run.
  const onSaveCloseDate = useCallback(
    async (iso: string, note = '') => {
      if (!liveMode) {
        toast('This sample deal is read-only.', { type: 'info' });
        return;
      }
      // The close date IS an engine input — `revenue.py::projection_deal_years`
      // reads it to set the projection start year — so it carries a
      // justification like any other, AND the model has to re-run for the
      // change to land. Financials → Projections renders the Base year from
      // `revenue.projection_deal_years`, an ENGINE OUTPUT: refetching the deal
      // and the timeline cannot move it, because nothing recomputes the engine
      // output until a run. Saving a new close date and watching the Base year
      // sit unchanged is exactly what Sam reported (2026-09-15, "base year /
      // acquisition date ... not propagating").
      // The ONE close-date save path (shared with the Future P&L's
      // calendar_unknown state): `closeDatePatch` + the deal PATCH.
      let next: Record<string, unknown>;
      try {
        next = closeDatePatch(invOverrides, iso, note);
      } catch (err) {
        toast(err instanceof Error ? err.message : NOTE_REQUIRED_MESSAGE, { type: 'error' });
        return;
      }
      try {
        await api.deals.update(dealId, { field_overrides: next });
        toast('Acquisition date saved — re-running the model…', { type: 'success' });
        void refreshDeal?.();
        // The timeline is computed on read, so it can refresh immediately.
        refreshTimeline();
        // The projection calendar is not: it needs the engines. Same debounce
        // as every other engine-input save on this tab.
        if (invRerunRef.current) clearTimeout(invRerunRef.current);
        invRerunRef.current = setTimeout(() => { void invRun.run(); }, 1200);
      } catch (err) {

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
      }
    },
    [invOverrides, dealId, liveMode, toast, refreshDeal, refreshTimeline, invRun],
  );

  // FON-44 §2 — the renovation WINDOW. `apps/worker/app/api/model.py` reads
  // `renovation_start_offset_months` and `renovation_duration_months` out of
  // `field_overrides` and hands them to `build_timeline`; there has simply been
  // no UI for either, so both rows badged "Linked" as if another engine owned
  // them. Like the close date they shape the timeline, not an engine result, so
  // the save refetches the timeline instead of re-running the model.
  const onSaveWindowMonths = useCallback(
    async (key: string, months: number, note = '') => {
      if (!liveMode) {
        toast('This sample deal is read-only.', { type: 'info' });
        return;
      }
      const patch = { [key]: months };
      if (!note.trim() && patchRequiresNote(patch)) {
        toast(NOTE_REQUIRED_MESSAGE, { type: 'error' });
        return;
      }
      const next = applyOverridePatch(invOverrides, patch, note);
      try {
        await api.deals.update(dealId, { field_overrides: next });
        toast('Saved — updating the timeline…', { type: 'success' });
        void refreshDeal?.();
        refreshTimeline();
      } catch (err) {

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
      }
    },
    [invOverrides, dealId, liveMode, toast, refreshDeal, refreshTimeline],
  );

  // Wave 2 P2.5 — local capex plan state (worker capex_plan output not wired yet).
  const [capexPlan, setCapexPlan] = useState<CapexPlanState>(DEFAULT_CAPEX_PLAN);

  // ─── Worker engine field reads (no fixtures — '—' until the engine emits) ──
  const wPurchase = getEngineField<number>(outputs, 'capital', 'purchase_price');
  const wPricePerKey = getEngineField<number>(outputs, 'capital', 'price_per_key');
  const wEntryCap = getEngineField<number>(outputs, 'capital', 'entry_cap_rate');
  const wTotalCapital =
    getEngineField<number>(outputs, 'capital', 'total_capital_usd') ??
    getEngineField<number>(outputs, 'capital', 'total_capital');
  const wTotalCapitalPerKey = getEngineField<number>(outputs, 'capital', 'total_capital_per_key');
  const wEquity = getEngineField<number>(outputs, 'capital', 'equity_amount');
  const wDebtAmount = getEngineField<number>(outputs, 'capital', 'debt_amount');
  const wLoanAmount = getEngineField<number>(outputs, 'debt', 'loan_amount');

  const wExpenseYears = getEngineField<ExpenseYearLite[]>(outputs, 'expense', 'years');
  // FON-59 #1 / FON-67 #2 — Entry / Run-Rate NOI is the BEFORE-reserve basis
  // (`noi_institutional`), the same field Overview reads, so the two tabs and
  // their derived entry cap rates agree. `?? noi` keeps pre-upgrade runs
  // rendering; the label then says the basis is unconfirmed.
  const wEntryNoi = noiBeforeReserve(wExpenseYears?.[0]);
  const wYearOneNoi = wEntryNoi.value;

  const wGrossSale = getEngineField<number>(outputs, 'returns', 'gross_sale_price');
  const wExitCap = getEngineField<number>(outputs, 'returns', 'exit_cap_rate');
  const wTerminalNoi =
    getEngineField<number>(outputs, 'returns', 'terminal_noi_usd') ??
    getEngineField<number>(outputs, 'returns', 'terminal_noi');
  const wSellingCosts = getEngineField<number>(outputs, 'returns', 'selling_costs');
  // FON-44 (R-059) — which NOI the reversion capitalized, and its period.
  // Older runs carry neither → the Exit rows keep today's forward-12 wording.
  const wExitNoiBasis = getEngineField<ExitNoiBasis>(outputs, 'returns', 'exit_noi_basis');
  const wExitNoiPeriodLabelRaw = getEngineField<string>(outputs, 'returns', 'exit_noi_period_label');
  const wExitNoiPeriodLabel =
    typeof wExitNoiPeriodLabelRaw === 'string' && wExitNoiPeriodLabelRaw.trim()
      ? wExitNoiPeriodLabelRaw.trim()
      : undefined;
  // FON-98 — when the exit basis is Stabilized NOI, the basis row names the
  // stabilized year WITH the anchor it counts from, exactly as the Overview's
  // Stabilization Year reads, plus the Sam #7 exception note when the
  // reopening date could not anchor the default. Read off the one block the
  // expense engine publishes; no block → no caption, never a guessed year.
  const stabBlock = stabilizedYearBlock(getEngineField<unknown>(outputs, 'expense'));
  const exitBasisStabilizedNote =
    wExitNoiBasis === 'stabilized' && stabBlock
      ? [
          `Stabilized year: ${stabilizationAnchorCaption(stabBlock)}.`,
          stabilizationAnchorFallbackNote(stabBlock),
        ].filter(Boolean).join(' ')
      : undefined;
  const wHoldYears = getEngineField<number>(outputs, 'returns', 'hold_years');
  // E-022 (FON-44) — Hold Period is the analyst's INPUT; the engine's
  // `returns.hold_years` is only its echo. When Returns fails or is skipped
  // (Debt failed → Returns skipped), that echo is the LAST GOOD run's value,
  // so a freshly saved 5 kept reading as the old 7 and looked lost — the
  // audit log said saved, the row said otherwise. The saved override is the
  // analyst's own number: read it first. Never a fabricated default.
  const holdYearsOverride = numericOverride(invOverrides, 'hold_years');
  const returnsRow = outputs?.engines?.returns;
  // `skipped` is a worker status the TS union does not list — compare as text.
  const returnsStatus = returnsRow?.status as string | undefined;
  const returnsRan =
    returnsRow?.outputs != null && returnsStatus !== 'failed' && returnsStatus !== 'skipped';

  const wCapitalUses = getEngineField<Array<{ label?: string; amount?: number }>>(
    outputs, 'capital', 'uses',
  );
  const findUse = (re: RegExp): number | undefined => {
    const hit = (wCapitalUses ?? []).find((u) => re.test(String(u?.label ?? '')));
    return typeof hit?.amount === 'number' ? hit.amount : undefined;
  };

  const hasCapitalOutput = wPurchase != null || wPricePerKey != null || wEntryCap != null;

  const propertyKeys = (deal?.keys && deal.keys > 0) ? deal.keys : undefined;
  const has = (v: number | undefined): v is number => v != null && Number.isFinite(v);
  const overridden = (key: string): boolean => invOverrides[key] !== undefined;

  if (!hasCapitalOutput) {
    return (
      <div className="flex gap-4">
        <div className="flex-1 min-w-0">
          <IntroCard
            dismissKey="investment-intro"
            title="The Investment Engine"
            body={
              <>
                Defines the deal structure: what you&apos;re buying, what you&apos;re paying,
                when you&apos;re selling. Sources &amp; Uses, key dates, and the entry cap rate live
                here. This is the starting point of the model — every other engine builds on it.
              </>
            }
          />
          <EngineHeader
            name="Investment Engine"
            desc="Defines deal structure, purchase price, key dates, and investment thesis for the transaction."
            outputs={['Purchase Price', 'Price/Key', 'Entry Cap', '+1']}
            dependsOn={null}
            dealId={dealId}
            engineName="capital"
            runMode="all"
            lastRunRows={outputs ? Object.values(outputs.engines ?? {}) : undefined}
            onRunStart={() => setComputing(true)}
            onRunComplete={() => {
              setComputing(false);
              setRunToken(Date.now());
            }}
          />
          <CapitalUnavailable
            dealId={dealId}
            capitalRow={outputs?.engines?.capital}
            overrides={invOverrides}
            dealKeys={deal?.keys ?? null}
            editable={liveMode}
            onSaved={() => { void refreshDeal?.(); }}
            onRun={() => invRun.run()}
            runner={invRun}
            runInFlight={runInFlight}
          />
          <EngineRunHistory dealId={dealId} />
        </div>
        <EngineRightRail />
      </div>
    );
  }

  // ─── Derived model (all values engine-sourced) ────────────────────────
  const keys = propertyKeys;
  const entryNoi = wYearOneNoi;
  const pricePerKey = wPricePerKey;
  const purchase = wPurchase
    ?? (has(pricePerKey) && has(keys) ? pricePerKey * keys : undefined);
  // FON-122 (Sam, 2026-11-23) — the entry NOI is Year 1 with no closure and no
  // displacement (the engine's `run_rate_noi_at_entry`), preferred whenever the
  // run published it; an older run's open hotel falls back to its Year 1.
  const atEntry = closedAtEntry(
    getEngineField<number>(outputs, 'revenue', 'closed_months'),
    getEngineField<number>(outputs, 'expense', 'run_rate_noi_at_entry'),
    purchase,
    getEngineField<string>(outputs, 'expense', 't12_period_end'),
    getEngineField<number>(outputs, 'expense', 't12_months_before_close'),
    entryNoi,
    // Fix 2026-11-28 — the engine's stamp: the basis is read from it, never
    // from `run_rate_noi_at_entry` being present (an earlier run's figure).
    getEngineField<string>(outputs, 'expense', 'run_rate_noi_basis'),
  );
  // FON-122 — "n/a, …" when a closed-at-purchase hotel has no cap to print;
  // the cap's refusal reason (rule b) heads its note whenever there is one.
  const { na: capNa } = atEntry;
  const capRefusal = entryCapRefusalDefinition(atEntry);
  // Review 2026-11-27 (nit 4) / fix 2026-11-28 — the two rows say which figure
  // the entry NOI on screen is (`atEntry.entryBasis`), in the same words as the
  // exports: the basis for a stamped entry NOI only, "projected" when the run
  // published none, "earlier run" when it published one without the stamp.
  const entryCap = atEntry.closed
    ? atEntry.cap
    : has(atEntry.cap)
      ? atEntry.cap
      : (has(entryNoi) && has(purchase) && purchase > 0)
        ? entryNoi / purchase
        : wEntryCap;
  // FON-122 — the in-place cap beside it: the T-12's own NOI before reserve ÷ price.
  const inPlace = inPlaceCap(getEngineField<number>(outputs, 'expense', 't12_ebitda'), purchase);
  // W5 "price" — Entry Cap and Price / Key are the LAST RUN's figures. Between
  // a price save and the run that uses it they would silently disagree with
  // the Purchase Price row (which shows the saved price at once), so they say
  // so: "re-running…" while the run is in flight, "pending run" when the
  // saved price is not the one the last run used (e.g. its kickoff failed).
  const savedPrice = numericOverride(invOverrides, 'purchase_price');
  const priceRunMarker: string | undefined = runInFlight
    ? 're-running…'
    : savedPrice != null && has(purchase) && Math.abs(savedPrice - purchase) > 1
      ? 'pending run — the last run used a different price'
      : undefined;
  const closing = findUse(/closing/i);
  const closingPct = (has(closing) && has(purchase) && purchase > 0) ? closing / purchase : undefined;

  const renoBudget = findUse(/renovat/i);
  // Hard / soft / professional-fee split — read straight from the capital
  // engine's renovation_breakdown output (defaults 75/15/10, per
  // design/canonical/Investment Tab.dc.html), never re-derived from the total
  // here. Absent (no renovation budget → breakdown is null) renders '—'.
  const renoBreakdown = getEngineField<{ hard?: number; soft?: number; fees?: number }>(outputs, 'capital', 'renovation_breakdown');
  const renoHard = renoBreakdown?.hard;
  const renoSoft = renoBreakdown?.soft;
  const renoProf = renoBreakdown?.fees;
  // FON-71 follow-up — renovation contingency fold-in. Base = analyst budget;
  // Total = base + contingency (== the "Renovation" use line). Fall back to the
  // Renovation use line for engines predating these fields; with no contingency
  // base/total coincide, so the display is unchanged.
  const renoBaseW = getEngineField<number>(outputs, 'capital', 'renovation_base_usd');
  const renoContPctW = getEngineField<number>(outputs, 'capital', 'renovation_contingency_pct');
  const renoContUsdW = getEngineField<number>(outputs, 'capital', 'renovation_contingency_usd');
  const renoTotalW = getEngineField<number>(outputs, 'capital', 'renovation_total_usd');
  const renoBase = has(renoBaseW) ? renoBaseW : renoBudget;
  const renoTotal = has(renoTotalW) ? renoTotalW : renoBudget;
  const renoContPct = renoContPctW;
  const renoCont = renoContUsdW;
  // E-021 (FON-44) — "the renovation placeholder could be adjusted, but the
  // basis for the initial amount was unclear." State the basis from RECORDED
  // data only (lib/renovationBasis): the analyst's override note off the deal
  // row's `{value, note}` envelope, the OM row the worker read it off
  // (`assumption_sources.source_fields.renovation_budget` — the runner never
  // flips the `seed` label for OM capital keys, so the recorded row is the
  // document signal), the seed read per key over this deal's key count, or
  // "basis not recorded". Nothing here is invented.
  const renoOverrideRaw = invOverrides['renovation_budget'];
  const renoOverrideNote =
    renoOverrideRaw && typeof renoOverrideRaw === 'object' && 'note' in renoOverrideRaw
      ? String((renoOverrideRaw as { note?: unknown }).note ?? '')
      : null;
  const renoBasis = renovationBasis({
    amount: renoBase,
    keys,
    source: renoSource?.source ?? null,
    field: renoSource?.field ?? null,
    overridden: overridden('renovation_budget'),
    overrideNote: renoOverrideNote,
    contingencyPct: renoContPct,
  });
  // Clicking the basis walks the assumption to its source in the existing
  // lineage drawer — the same `assumption:` / `override:` / `seed:` root
  // candidates `help/Sourced` offers, so an overridden or seeded value lands
  // on its own node.
  const traceRenovation = () => openLineage({
    dealId,
    rootId: ['assumption:renovation_budget', 'override:renovation_budget', 'seed:renovation_budget'],
    title: 'Renovation Budget',
  });

  const totalUses = wTotalCapital;
  const totalUsesPerKey = has(wTotalCapitalPerKey)
    ? wTotalCapitalPerKey
    : (has(totalUses) && has(keys) ? totalUses / keys : undefined);
  const loan = wLoanAmount ?? wDebtAmount;
  const equity = has(wEquity)
    ? wEquity
    : (has(totalUses) && has(loan) ? totalUses - loan : undefined);

  const terminalNoi = wTerminalNoi;
  const exitCap = wExitCap;
  const grossExit = wGrossSale;
  const exitPerKey = (has(grossExit) && has(keys)) ? grossExit / keys : undefined;
  const sellingCosts = wSellingCosts;
  // FON-44 §1 (Sam, 9/11) — "the underlying 2.00% is currently hidden; only the
  // calculated dollar amount is displayed." The rate is a real, routed engine
  // assumption (`engine_runner` seeds `selling_costs_pct: 0.02`, `returns.py`
  // consumes it); it simply had no row. Read it from the returns engine's own
  // declared input for `selling_costs` — the SAME run the dollar figure below
  // comes from, so the two can never disagree — falling back to the ratio of
  // the two engine outputs (`selling_costs = gross_sale_price ×
  // selling_costs_pct`, returns.py:484) on a run whose provenance sidecar
  // predates the trace. Never a hard-coded 2%.
  //
  // FON-69 (Sam, 2026-11-16) — the analyst's SAVED override is read FIRST,
  // under the one key the editor writes and the engine consumes
  // (`selling_costs_pct`). The provenance graph behind `returnsTrace` is
  // fetched once per deal (ValueTraceProvider), so after a save → re-run the
  // dollar figure below moved to 2.5% of the exit while this row kept
  // echoing the previous run's 2.00% and the editor opened at 2.00 — a value
  // the analyst could neither see nor revert. Same guard `hold_years`
  // (E-022) and the Y1 displacement inputs already carry on this tab.
  const sellingPct = ((): number | undefined => {
    const saved = numericOverride(invOverrides, 'selling_costs_pct');
    if (saved != null) return saved;
    const traced = returnsTrace
      .get('selling_costs')
      ?.inputs?.find((i) => i.assumption_key === 'selling_costs_pct' || i.name === 'selling_costs_pct');
    if (typeof traced?.value === 'number') return traced.value;
    return (has(sellingCosts) && has(grossExit) && grossExit > 0)
      ? sellingCosts / grossExit
      : undefined;
  })();
  // Net of selling costs — undefined (→ '—') until BOTH are on the run; a
  // missing selling-cost figure is not a zero one.
  const netExit = has(grossExit) && has(sellingCosts)
    ? grossExit - sellingCosts
    : undefined;
  const holdYears = holdYearsOverride ?? wHoldYears;
  // The note rides beside the field ONLY while the analyst's saved value is
  // standing in for a Returns run that never completed. Once Returns runs,
  // engine and override agree and the note goes.
  const holdYearsNote =
    holdYearsOverride != null && !returnsRan ? 'saved · Returns not run' : null;

  // Formatting helpers matching the canonical (money / mm / pct).
  const money = (v: number | undefined): ReactNode => (has(v) ? fmtCurrency(v) : '—');
  const mm = (v: number | undefined): string => (has(v) ? fmtMillions(v, 2) : '—');
  const pctv = (v: number | undefined, d = 2): ReactNode => (has(v) ? fmtPct(v, d) : '—');

  return (
    <div className="flex gap-4">
      <div className="flex-1 min-w-0">
        <IntroCard
          dismissKey="investment-intro"
          title="The Investment Engine"
          body={
            <>
              Defines the deal structure: what you&apos;re buying, what you&apos;re paying,
              when you&apos;re selling. Sources &amp; Uses, key dates, and the entry cap rate live
              here. This is the starting point of the model — every other engine builds on it.
            </>
          }
        />
        <EngineHeader
          name="Investment Engine"
          desc="Deal structure, transaction capitalization and key dates — what we're buying, for how much, when, and the capital required to execute."
          outputs={['Purchase Price', 'Price/Key', 'Entry Cap', '+1']}
          dependsOn={null}
          complete
          dealId={dealId}
          engineName="capital"
          runMode="all"
          lastRunRows={outputs ? Object.values(outputs.engines ?? {}) : undefined}
          onRunStart={() => setComputing(true)}
          onRunComplete={() => {
            setComputing(false);
            setRunToken(Date.now());
          }}
        />

        <WhatJustHappened
          engine="capital"
          engineLabel="Capital"
          outputs={outputs}
          previous={previous}
          runToken={runToken}
        />

        <SubTabNav
          items={SUB_TABS.map((t) => ({ id: t.id, label: t.label }))}
          activeId={tab}
          onSelect={(id) => setTab(id as SubTab)}
          caption={SUB_CAPTION[tab]}
          style={{ marginBottom: 14 }}
        />

        <div className={cn(computing && 'relative pointer-events-none opacity-60')}>

          {tab === 'deal-summary' && (() => {
            // ─── KPI tiles (5) — design/canonical `kpis` ──────────────
            const kpis = [
              { label: 'Total Cost Basis', value: mm(totalUses), sub: has(totalUsesPerKey) ? `${fmtCurrency(totalUsesPerKey)} / key` : '' },
              // FON-122 — the entry cap on the entry NOI (Year 1, no closure or displacement), and the in-place (T-12) cap beside it when the T-12 states one. QA round 6: "entry cap", the one name (it said "going-in").
              { label: 'Purchase Price', value: mm(purchase), sub: has(entryCap) ? `${fmtPct(entryCap, 2)} entry cap${atEntry.normalized ? ` ${ON_UNDISPLACED_YEAR_ONE}` : atEntry.entryBasis === 'earlier_run' ? ` · ${ON_EARLIER_RUN}` : ''}${has(inPlace) ? ` · ${fmtPct(inPlace, 2)} in-place (T-12)` : ''}` : '' },
              // FON-101 — the tile names the source the budget is on (OM broker ·
              // PIP / CapEx document · analyst override) after the per-key figure.
              { label: 'Renovation / PIP', value: mm(renoTotal),
                sub: [
                  (has(renoTotal) && has(keys)) ? `${fmtCurrency(renoTotal / keys)} / key` : '',
                  renoSource?.source ? sourceLabel(renoSource.source) : '',
                ].filter(Boolean).join(' · ') },
              { label: 'Required Equity', value: mm(equity), sub: (has(equity) && has(totalUses) && totalUses > 0) ? `${fmtPct(equity / totalUses, 1)} of total uses` : '' },
              { label: 'Gross Exit Value', value: mm(grossExit), sub: has(exitCap) ? `${fmtPct(exitCap, 2)} exit cap` : '' },
            ];

            // ─── Acquisition section ──────────────────────────────────
            const acquisition: RowDef[] = [
              {
                id: 'keys', label: 'Keys', kind: 'doc', state: 'document_sourced',
                value: (
                  <KeysOverride dealId={dealId} currentKeys={keys} onSaved={() => refreshDeal()} />
                ),
              },
              {
                id: 'acqDate', label: 'Acquisition Date', kind: 'input',
                state: overridden('acquisition_close_date') ? 'assumption' : 'assumption',
                overridden: overridden('acquisition_close_date'),
                value: (
                  <CloseDateField
                    iso={((): string | null => {
                      const v = overrideScalar(invOverrides, 'acquisition_close_date');
                      return (typeof v === 'string' ? v : null) ?? timeline?.close_date ?? null;
                    })()}
                    editable={liveMode}
                    onSave={onSaveCloseDate}
                    noteKey="acquisition_close_date"
                  />
                ),
              },
              {
                id: 'entryNoi', label: `Entry / Run-Rate ${wEntryNoi.label}`, kind: 'linked', state: 'linked',
                value: has(atEntry.entryNoi) ? money(atEntry.entryNoi) : atEntry.closed ? NOT_YET_OPEN : money(entryNoi), link: { label: '→ P&L', tab: 'pl' },
                // FON-44 — the headline NOI states its basis (full definition in Methodology);
                // FON-122 — and that it is Year 1 with no closure and no displacement.
                note: entryNoiRowNote(atEntry, wEntryNoi.basisConfirmed ? NOI_BEFORE_RESERVE_DEFINITION : null) ?? undefined,
              },
              {
                // QA round 6 (Sam, 2026-12-11; review F42) — ONE name for the entry cap: the row is
                // called what the IC Memo tile, the PDF and the workbook call it, via the same chooser
                // (`entryCapLabel`, mirroring the worker's `entry_cap_label`). It used to say "Entry Cap Rate".
                id: 'entryCap', label: entryCapLabel(atEntry), kind: 'calc',
                state: tracedState('capital', 'entry_cap_rate') ?? 'calculated',
                value: capNa ?? pctv(entryCap, 2),
                // FON-122 — the basis sentence sits on the Entry NOI row above; this row carries the brief
                // formula (review 2026-11-27: `ENTRY_CAP_SUB`, no longer the same 70-character sentence twice)
                // only when the entry NOI is not the projected Year 1; on a projected
                // fallback it says so and asks for a re-run (nit 4).
                // Rule (b): the refusal reason first (then where to look), else the brief formula / the earlier-run or projected sentence.
                note: [capRefusal ? (capNa ? `${capRefusal} · See Yield on Cost on Returns` : capRefusal) : atEntry.normalized ? ENTRY_CAP_SUB : has(entryCap) ? entryCapFallbackSub(atEntry) : null, priceRunMarker, compCapRangeHint(compCapRange)].filter(Boolean).join(' · ') || undefined,
              },
              {
                // FON-122 — the in-place cap: the T-12's own NOI before reserve ÷ price; "—" when it states none.
                id: 'inPlaceCap', label: IN_PLACE_CAP_LABEL, kind: 'calc',
                state: has(inPlace) ? 'calculated' : 'awaiting_data',
                value: pctv(inPlace, 2),
                note: [has(inPlace) ? IN_PLACE_CAP_SUB : IN_PLACE_CAP_MISSING, has(inPlace) ? priceRunMarker : null].filter(Boolean).join(' · ') || undefined,
              },
              {
                id: 'purchase', label: 'Purchase Price', kind: 'input', bold: true,
                state: overridden('purchase_price') ? 'assumption' : (tracedState('capital', 'purchase_price') ?? 'calculated'),
                overridden: overridden('purchase_price'),
                // W5 "price" — the shared editor (Overview uses the same one):
                // writes the analyst override and runs the model.
                value: (
                  <PurchasePriceField dealId={dealId} overrides={invOverrides} enginePrice={purchase}
                    editable={liveMode} onSaved={() => { void refreshDeal?.(); }} runner={invRun}
                    color={valueColor('input', true, overridden('purchase_price'))} bold />
                ),
              },
              { id: 'ppk', label: 'Purchase Price / Key', kind: 'calc', state: 'calculated', value: money(pricePerKey), note: priceRunMarker },
              {
                id: 'closingPct', label: 'Closing Costs %', kind: 'input',
                state: overridden('closing_costs_pct') ? 'assumption' : 'assumption',
                overridden: overridden('closing_costs_pct'),
                value: (
                  <AssumptionField value={closingPct} editable={liveMode} format={(v) => fmtPct(v, 2)}
                    toDraft={(v) => (v * 100).toFixed(2)} suffix="%"
                    parse={(s) => { const n = parseFloat(s); return Number.isFinite(n) && n >= 0 ? n / 100 : null; }}
                    unit="pct_fraction" onSave={(v, note) => onSaveAssumption('closing_costs_pct', v, note)}
                    noteKey="closing_costs_pct" testId="closing-costs-pct" width="w-20"
                    color={valueColor('input', false, overridden('closing_costs_pct'))} />
                ),
              },
              {
                id: 'closing', label: 'Acquisition / Closing Costs', kind: 'calc',
                state: tracedState('capital', 'closing_costs') ?? 'calculated', value: money(closing),
              },
            ];

            // ─── Exit / Reversion section ─────────────────────────────
            const exit: RowDef[] = [
              {
                id: 'holdYears', label: 'Hold Period', kind: 'input',
                state: overridden('hold_years') ? 'assumption' : 'assumption',
                overridden: overridden('hold_years'),
                note: holdDealTypeBadge && !overridden('hold_years')
                  ? `${holdDealTypeBadge}. ${HOLD_DEAL_TYPE_DEFAULT_EXPLANATION}`
                  : undefined,
                value: (
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                    {holdYearsNote && (
                      <span
                        data-testid="hold-years-note"
                        style={{ fontSize: 10.5, color: palette.textMuted, whiteSpace: 'nowrap' }}
                      >
                        {holdYearsNote}
                      </span>
                    )}
                    <AssumptionField value={holdYears} editable={liveMode} format={(v) => `${v} years`}
                      toDraft={(v) => String(v)} suffix="yrs"
                      parse={(s) => { const n = parseInt(s, 10); return Number.isFinite(n) && n > 0 && n <= 20 ? n : null; }}
                      unit="years" onSave={(v, note) => onSaveAssumption('hold_years', v, note)}
                      noteKey="hold_years" testId="hold-years" width="w-16"
                      color={valueColor('input', false, overridden('hold_years'))} />
                  </span>
                ),
              },
              { id: 'exitDate', label: 'Exit Date', kind: 'calc', state: 'calculated', value: timeline?.exit_date ? fmtISODate(timeline.exit_date) : '—' },
              {
                id: 'exitNoiBasis', label: 'Exit NOI basis', kind: 'input', state: 'assumption',
                overridden: overridden('exit_noi_basis'),
                note: wExitNoiBasis === 'override'
                  ? 'An Exit NOI override is in effect — it wins over either basis until it is cleared.'
                  : exitBasisStabilizedNote,
                value: (
                  <ExitNoiBasisSelect
                    value={
                      pendingExitBasis
                      ?? asBasisChoice(overrideScalar(invOverrides, 'exit_noi_basis'))
                      ?? asBasisChoice(wExitNoiBasis)
                      ?? 'forward_12m'
                    }
                    editable={liveMode}
                    onChange={(v) => { void onSaveExitNoiBasis(v); }}
                  />
                ),
              },
              {
                id: 'fwdNoi',
                label: wExitNoiPeriodLabel ? `Exit NOI (${wExitNoiPeriodLabel})` : 'Forward 12-Month NOI',
                kind: 'linked', state: 'linked',
                value: money(terminalNoi), link: { label: '→ P&L', tab: 'pl' },
              },
              {
                id: 'exitCap', label: 'Exit Cap Rate', kind: 'input',
                state: overridden('exit_cap_rate') ? 'assumption' : 'assumption',
                overridden: overridden('exit_cap_rate'),
                value: (
                  <AssumptionField value={exitCap} editable={liveMode} format={(v) => fmtPct(v, 2)}
                    toDraft={(v) => (v * 100).toFixed(2)} suffix="%"
                    parse={(s) => { const n = parseFloat(s); return Number.isFinite(n) && n > 0 ? n / 100 : null; }}
                    unit="pct_fraction" onSave={(v, note) => onSaveAssumption('exit_cap_rate', v, note)}
                    noteKey="exit_cap_rate" testId="exit-cap-rate" width="w-20"
                    color={valueColor('input', false, overridden('exit_cap_rate'))} />
                ),
              },
              {
                id: 'grossExit', label: 'Gross Exit Value', kind: 'calc', bold: true,
                state: tracedState('returns', 'gross_sale_price') ?? 'calculated', value: money(grossExit),
              },
              { id: 'exitPerKey', label: 'Exit Value / Key', kind: 'calc', state: 'calculated', value: money(exitPerKey) },
              {
                id: 'sellingCostsPct', label: 'Disposition Cost %', kind: 'input',
                // Always an analyst assumption — seeded or overridden, never
                // calculated; the OVERRIDDEN flag is what turns the value blue.
                state: 'assumption',
                overridden: overridden('selling_costs_pct'),
                note: 'Blended cost of SELLING the asset — brokerage, legal, transfer. Separate from the acquisition Closing Costs % above.',
                value: (
                  <AssumptionField value={sellingPct} editable={liveMode} format={(v) => fmtPct(v, 2)}
                    toDraft={(v) => (v * 100).toFixed(2)} suffix="%"
                    parse={(s) => { const n = parseFloat(s); return Number.isFinite(n) && n >= 0 ? n / 100 : null; }}
                    unit="pct_fraction" onSave={(v, note) => onSaveAssumption('selling_costs_pct', v, note)}
                    noteKey="selling_costs_pct" testId="disposition-cost-pct" width="w-20"
                    color={valueColor('input', false, overridden('selling_costs_pct'))} />
                ),
              },
              {
                id: 'sellingCosts', label: 'Disposition Costs', kind: 'calc',
                state: tracedState('returns', 'selling_costs') ?? 'calculated', value: money(sellingCosts),
              },
              { id: 'transferTax', label: 'Transfer Tax', kind: 'awaiting', state: 'awaiting_data', value: '—' },
              {
                id: 'netExit', label: 'Net Exit Proceeds', kind: 'calc', bold: true,
                state: 'calculated', value: money(netExit),
              },
            ];

            // ─── Initial Renovation / PIP section ─────────────────────
            // Renovation window (start + duration) comes from the worker's FON-71
            // timeline endpoint (`Renovation` event); '—' until the close date is
            // set or when the deal has no renovation budget.
            const renoEvent = (timeline?.events ?? []).find((ev) => /renov/i.test(ev.event));
            const renoStartAvail = !!renoEvent?.start;
            const renoDurAvail = !!(renoEvent && (renoEvent.duration_months ?? 0) > 0);
            // Renovation Start is PERSISTED as a month offset from close, so the
            // editor edits months while the row displays the date the worker
            // resolved — no fabricated calendar picker, and no second copy of
            // the worker's default offset in the browser: the effective offset
            // is read back out of the dates the timeline endpoint returned.
            const renoStartOffset = monthsBetween(timeline?.close_date, renoEvent?.start)
              ?? numericOverride(invOverrides, 'renovation_start_offset_months');
            const renoDurationMonths = renoEvent?.duration_months
              ?? numericOverride(invOverrides, 'renovation_duration_months');
            const closeDateLabel = fmtISODate(timeline?.close_date);
            const renovation: RowDef[] = [
              { id: 'renoBudget', label: 'Renovation Budget', kind: 'input', bold: false,
                state: overridden('renovation_budget') ? 'assumption' : 'assumption',
                overridden: overridden('renovation_budget'),
                // FON-101 — the basis line plus the source chip (OM broker / PIP
                // document / override), clickable through to the document.
                basis: (
                  <span style={{ display: 'inline-flex', flexDirection: 'column', gap: 2 }}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <RenovationBasisLine basis={renoBasis} onTrace={traceRenovation} />
                      {renoSource?.source && (
                        <span data-testid="renovation-budget-source-chip">
                          <AssumptionBadge source={renoSource.source} documentId={renoSource.field?.document_id ?? renoSource.docId} dealId={dealId} />
                        </span>
                      )}
                    </span>
                    {/* FON-89 — the Year-1 displacement verdict, the worker's
                        sentence verbatim. The budget never displaces Year 1 by
                        itself (Sam, 2026-10-15); only the explicit Y1
                        displacement inputs further down this section, or the
                        renovation displacement schedule in its footer, do. */}
                    {displacementLine && (
                      <span
                        data-testid="renovation-displacement-status"
                        data-displacement-state={displacementLine.state}
                        data-displacement-tone={displacementLine.tone}
                        style={{
                          fontSize: 10.5, lineHeight: 1.45,
                          color: displacementLine.tone === 'on' ? palette.textSecondary : palette.textMuted,
                        }}
                      >
                        <span style={{ fontWeight: 600 }}>Y1 renovation impact</span>
                        {' · '}{displacementLine.text}
                      </span>
                    )}
                  </span>
                ),
                value: (
                  <AssumptionField value={renoBase} editable={liveMode} format={fmtCurrency}
                    toDraft={(v) => String(Math.round(v))}
                    parse={(s) => { const n = parseFloat(s.replace(/[,$\s]/g, '')); return Number.isFinite(n) && n >= 0 ? n : null; }}
                    unit="usd" onSave={(v, note) => onSaveAssumption('renovation_budget', v, note)}
                    noteKey="renovation_budget" testId="renovation-budget" width="w-36"
                    color={valueColor('input', false, overridden('renovation_budget'))} />
                ),
              },
              { id: 'renoPerKey', label: 'Budget / Key', kind: 'calc', state: 'calculated', value: (has(renoBase) && has(keys)) ? money(renoBase / keys) : '—' },
              // Base budget = the analyst's renovation budget (hard+soft+fees),
              // before contingency.
              { id: 'renoBase', label: 'Base Budget', kind: 'calc', state: 'calculated', value: money(renoBase) },
              { id: 'renoHard', label: 'Hard Costs', kind: 'calc', state: 'calculated', value: money(renoHard), note: '75% of base budget per the PIP scope of work' },
              { id: 'renoSoft', label: 'Soft Costs', kind: 'calc', state: 'calculated', value: money(renoSoft) },
              { id: 'renoProf', label: 'Professional Fees', kind: 'calc', state: 'calculated', value: money(renoProf) },
              // Renovation contingency % (of hard costs) — analyst input that
              // folds into the renovation total below.
              { id: 'renoContPct', label: 'Contingency %', kind: 'input',
                state: overridden('renovation_contingency_pct') ? 'assumption' : 'assumption',
                overridden: overridden('renovation_contingency_pct'),
                note: 'Percent of renovation hard costs — folds into the total below',
                value: (
                  <AssumptionField value={renoContPct} editable={liveMode} format={(v) => fmtPct(v, 1)}
                    toDraft={(v) => (v * 100).toFixed(2)} suffix="%"
                    parse={(s) => { const n = parseFloat(s); return Number.isFinite(n) && n >= 0 ? n / 100 : null; }}
                    unit="pct_fraction" onSave={(v, note) => onSaveAssumption('renovation_contingency_pct', v, note)}
                    noteKey="renovation_contingency_pct" testId="renovation-contingency-pct" width="w-20"
                    color={valueColor('input', false, overridden('renovation_contingency_pct'))} />
                ),
              },
              { id: 'renoCont', label: 'Contingency', kind: 'calc', state: 'calculated', value: money(renoCont) },
              { id: 'renoTotal', label: 'Total Renovation / PIP', kind: 'calc', bold: true, state: 'calculated', value: money(renoTotal) },
              { id: 'renoTotalKey', label: '$ / Key', kind: 'calc', state: 'calculated', value: (has(renoTotal) && has(keys)) ? money(renoTotal / keys) : '—' },
              { id: 'renoSf', label: '$ / SF', kind: 'awaiting', state: 'awaiting_data', value: '—' },
              // FON-44 §2 (Sam, 9/11): "Renovation Start and Duration show the
              // green linked indicator … Timeline identifies these as Investment
              // assumptions." They are — and the worker has always accepted both
              // as overrides. Blue dot, editable, owned here.
              { id: 'renoStart', label: 'Renovation Start', kind: 'input',
                state: overridden('renovation_start_offset_months') ? 'assumption'
                  : renoStartOffset != null ? 'assumption' : 'awaiting_data',
                overridden: overridden('renovation_start_offset_months'),
                note: renoStartAvail
                  ? `Months after the acquisition close (${closeDateLabel}) — edit the offset, the date follows`
                  : 'Set the Acquisition Date above to resolve this to a calendar date',
                value: (
                  <AssumptionField
                    value={renoStartOffset}
                    editable={liveMode}
                    format={(v) => (renoStartAvail ? fmtISODate(renoEvent!.start) : `${v} months after close`)}
                    toDraft={(v) => String(v)} suffix="months after close"
                    parse={(s) => { const n = parseInt(s, 10); return Number.isFinite(n) && n >= 0 && n <= 120 ? n : null; }}
                    unit="months"
                    onSave={(v, note) => onSaveWindowMonths('renovation_start_offset_months', v, note)}
                    noteKey="renovation_start_offset_months" testId="renovation-start-offset" width="w-16"
                    color={valueColor('input', false, overridden('renovation_start_offset_months'))} />
                ),
              },
              { id: 'renoDuration', label: 'Duration', kind: 'input',
                state: overridden('renovation_duration_months') ? 'assumption'
                  : renoDurAvail ? 'assumption' : 'awaiting_data',
                overridden: overridden('renovation_duration_months'),
                value: (
                  <AssumptionField
                    value={renoDurationMonths}
                    editable={liveMode}
                    format={(v) => `${v} months`}
                    toDraft={(v) => String(v)} suffix="months"
                    parse={(s) => { const n = parseInt(s, 10); return Number.isFinite(n) && n > 0 && n <= 120 ? n : null; }}
                    unit="months"
                    onSave={(v, note) => onSaveWindowMonths('renovation_duration_months', v, note)}
                    noteKey="renovation_duration_months" testId="renovation-duration" width="w-16"
                    color={valueColor('input', false, overridden('renovation_duration_months'))} />
                ),
              },
              // Sam, 2026-10-15 — Year-1 renovation impact comes ONLY from these
              // explicit assumptions (or the renovation displacement schedule in
              // this section's footer, which the engine applies INSTEAD of these
              // when it is set), never from the budget above. The value is
              // the persisted override when one exists (the loader applies that
              // same override, but `displacement_status` is fetched once per deal
              // and would echo the pre-save 0.0% beside an "Analyst override"
              // badge until the page remounts), else the loader's own
              // (displacement_status), else "—". Engine inputs, so a
              // justification note is required; 0–50% per the revenue engine's
              // schema bound.
              { id: 'renoY1OccDisp', label: 'Y1 Rooms Offline (Occupancy Displacement)', kind: 'input',
                state: 'assumption',
                overridden: overridden('y1_occupancy_displacement_pct'),
                note: 'Year-1 occupancy reduction while rooms are out of service — 0% unless set',
                value: (
                  <AssumptionField
                    value={numericOverride(invOverrides, 'y1_occupancy_displacement_pct') ?? displacementStatus?.y1_occupancy_displacement_pct ?? undefined}
                    editable={liveMode} format={(v) => fmtPct(v, 1)}
                    toDraft={(v) => (v * 100).toFixed(1)} suffix="%"
                    parse={(s) => { const n = parseFloat(s); return Number.isFinite(n) && n >= 0 && n <= 50 ? n / 100 : null; }}
                    unit="pct_fraction" onSave={(v, note) => onSaveAssumption('y1_occupancy_displacement_pct', v, note)}
                    noteKey="y1_occupancy_displacement_pct" testId="y1-occupancy-displacement" width="w-20"
                    color={valueColor('input', false, overridden('y1_occupancy_displacement_pct'))} />
                ),
              },
              { id: 'renoY1AdrDisp', label: 'Y1 Rate (ADR) Displacement', kind: 'input',
                state: 'assumption',
                overridden: overridden('y1_adr_displacement_pct'),
                note: 'Year-1 ADR reduction for disruption pricing — 0% unless set',
                value: (
                  <AssumptionField
                    value={numericOverride(invOverrides, 'y1_adr_displacement_pct') ?? displacementStatus?.y1_adr_displacement_pct ?? undefined}
                    editable={liveMode} format={(v) => fmtPct(v, 1)}
                    toDraft={(v) => (v * 100).toFixed(1)} suffix="%"
                    parse={(s) => { const n = parseFloat(s); return Number.isFinite(n) && n >= 0 && n <= 50 ? n / 100 : null; }}
                    unit="pct_fraction" onSave={(v, note) => onSaveAssumption('y1_adr_displacement_pct', v, note)}
                    noteKey="y1_adr_displacement_pct" testId="y1-adr-displacement" width="w-20"
                    color={valueColor('input', false, overridden('y1_adr_displacement_pct'))} />
                ),
              },
            ];

            // ─── Ongoing Capex section (hold-period, funded from operations) ──
            const ongoing: RowDef[] = [
              // The reserve is the operating model's ``ffe_reserve_pct``
              // assumption — the one Ongoing-Capex dash whose absence the
              // worker can actually explain.
              { id: 'ffee', label: 'FF&E Reserve', kind: 'linked', state: 'linked', value: '—', reasonKey: 'ffe_reserve_pct', link: { label: '→ P&L', tab: 'pl' } },
              { id: 'roi', label: 'ROI Projects', kind: 'awaiting', state: 'awaiting_data', value: '—', note: 'Funded from operations — never appears in Sources & Uses' },
              { id: 'otherCapex', label: 'Other Recurring Capex', kind: 'awaiting', state: 'awaiting_data', value: '—', note: 'Awaiting the property condition assessment' },
            ];

            const sections: {
              title: string; note: string; rows: RowDef[]; formula?: string;
              /** FON-101 — rendered after the rows, before the formula strip. */
              extra?: ReactNode;
            }[] = [
              {
                title: 'Acquisition', note: `${TAB_LABEL.investment} owns these assumptions`, rows: acquisition,
                // FON-147 — price in, cap out, on the entry NOI the cap was struck on (`atEntry.cap`),
                // or the projected Year 1 when the run published no entry NOI (the cap's own fallback).
                formula: capNa ? undefined : entryCapFormulaLine(
                  atEntry.entryNoi ?? (atEntry.closed ? undefined : entryNoi), purchase, entryCap,
                  { currency: (v) => fmtCurrency(v), pct: (v) => fmtPct(v, 2) },
                ),
                extra: <EntryNoiDisclosure outputs={outputs} style={{ marginTop: 8 }} />,
              },
              {
                title: 'Exit / Reversion', note: 'One place for every exit assumption', rows: exit,
                formula: (has(terminalNoi) && has(exitCap) && has(grossExit) && has(netExit))
                  ? `${wExitNoiPeriodLabel ? `Exit NOI (${wExitNoiPeriodLabel})` : 'Forward NOI'} ${fmtCurrency(terminalNoi)} ÷ Exit Cap ${fmtPct(exitCap, 2)} → Gross Exit ${fmtCurrency(grossExit)} − costs → Net ${fmtCurrency(netExit)}`
                  : undefined,
              },
              // FON-44 §3 — the two PIPs are different buckets, named for what
              // each is. This one funds AT CLOSE and is already a line in
              // Sources & Uses; the Hold-Period Capex Plan below is funded from
              // operations and never appears there. Naming and copy only.
              {
                title: 'Initial Renovation / PIP', note: 'Day-one capital, funded at close', rows: renovation,
                // FON-101 — every candidate for the budget (OM figure, each PIP /
                // CapEx document with date + status), which one the model is on,
                // "Use this", and the Future CapEx documents that are reference only.
                extra: (
                  <>
                    {/* Sam, 2026-10-15 — the explicit renovation displacement
                        schedule. Off (no period) by default; when set it is the
                        only renovation impact the revenue engine applies. The
                        per-year factors printed under it are the worker's own
                        (displacement_status.schedule_by_year). */}
                    <RenovationDisplacementSchedule
                      periods={savedSchedule}
                      savedNote={noteOf(invOverrides[RENOVATION_SCHEDULE_KEY])}
                      byYear={displacementStatus?.schedule_by_year ?? null}
                      editable={liveMode}
                      onSave={onSaveSchedule}
                    />
                    <RenovationBudgetSources
                      dealId={dealId}
                      live={liveMode}
                      refreshKey={`${JSON.stringify(invOverrides['renovation_budget'] ?? null)}|${runToken ?? ''}`}
                      onUse={onUseRenovationCandidate}
                    />
                  </>
                ),
                formula: 'Already counted once in Sources & Uses, as the Renovation use line — the Hold-Period Capex Plan below is a different bucket, not a duplicate of this one.',
              },
              {
                title: 'Ongoing Capex', note: 'Hold-period capital · funded from operations', rows: ongoing,
                formula: 'Ongoing capex never enters Sources & Uses — only the day-one renovation above does.',
              },
            ];

            return (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                {/* KPI tiles */}
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(160px,1fr))', gap: 12 }}>
                  {kpis.map((k) => (
                    <KpiTile key={k.label} label={k.label} value={k.value} sub={k.sub || undefined} />
                  ))}
                </div>

                {/* Section cards */}
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(430px,1fr))', gap: 14 }}>
                  {sections.map((s) => (
                    <SectionCard key={s.title} title={s.title} note={s.note}>
                      {s.rows.map((r) => (
                        <SectionRow key={r.id} row={r} />
                      ))}
                      {s.extra}
                      {s.formula && (
                        <div style={{
                          marginTop: 10, background: palette.surfaceTint, border: `1px solid ${palette.border}`,
                          borderRadius: 7, padding: '8px 11px', fontSize: 11.5, color: palette.hoverInk, lineHeight: 1.5,
                        }}>
                          {s.formula}
                        </div>
                      )}
                    </SectionCard>
                  ))}
                </div>

                {/* Wave 2 P2.5 — interactive three-bucket capex plan (extends Ongoing Capex). */}
                <CapexPlanPanel
                  keys={keys}
                  revenueByYear={(() => {
                    const wRevYears = getEngineField<RevenueYearLite[]>(outputs, 'revenue', 'years');
                    return (wRevYears ?? []).map((y) => y.total_revenue);
                  })()}
                  holdYears={(holdYears as number | undefined) ?? 5}
                  state={capexPlan}
                  onChange={setCapexPlan}
                />

                {/* Wave 2 P2.6 — historical baseline (silent when no historical docs). */}
                <HistoricalBaselinePanel
                  baseline={historicalBaseline}
                  dealId={dealId}
                  forecastY1={(() => {
                    const rev = getEngineField<RevenueYearLite[]>(outputs, 'revenue', 'years');
                    const exp = getEngineField<ExpenseYearLite[]>(outputs, 'expense', 'years');
                    return { total_revenue: rev?.[0]?.total_revenue ?? null, noi: exp?.[0]?.noi ?? null };
                  })()}
                />

                {/* Debt configuration lives on the Debt tab; here debt is a read-only source. */}
                <div className="rounded-md border border-border bg-ink-50/40 px-4 py-3 flex items-center justify-between gap-3">
                  <div className="text-[12.5px] text-ink-600 leading-relaxed">
                    <span className="font-medium text-ink-900">Debt configuration lives on the Financing tab.</span>{' '}
                    Loan terms, tranches, and the schedule are managed there — debt shows here only as a source in Sources &amp; Uses.
                  </div>
                  <a href="?tab=debt" className="shrink-0 text-[12px] font-medium px-3 py-1.5 rounded-md border border-border text-brand-700 hover:bg-brand-50 whitespace-nowrap">
                    Open Financing tab →
                  </a>
                </div>
              </div>
            );
          })()}

          {tab === 'sources-and-uses' && (
            <SourcesUses outputs={outputs} money={money} keys={keys} />
          )}

          {tab === 'timeline' && (
            <TimelinePanel timeline={timeline} liveMode={liveMode} holdYears={holdYears} />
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
// Section row — canonical Deal Summary row (dot · label · link · value).
// ─────────────────────────────────────────────────────────────────────
function SectionRow({ row }: { row: RowDef }) {
  const color = valueColor(row.kind, !!row.bold, !!row.overridden);
  const valueIsNode = typeof row.value !== 'string' && typeof row.value !== 'number';
  // Phase 4.4 — a bare dash on a row whose assumption key the worker has
  // refused gets the reason on hover. Null reason (every build today, and
  // every row with no `reasonKey`) renders the glyph and nothing else.
  const reason = useRefusal(row.reasonKey);
  const refusable = row.value === REFUSAL_GLYPH && reason != null;
  return (
    <>
      <div style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12,
        fontSize: 13, padding: '7px 0', borderBottom: `1px solid ${palette.hairlineRow}`,
      }}>
        <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
          <ProvenanceDot state={row.state} size={8} />
          <span style={{ color: palette.textSecondary, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {row.label}
          </span>
          {row.link && (
            <a href={`?tab=${row.link.tab}`}
              style={{ fontSize: 10.5, color: palette.linkBlue, cursor: 'pointer', fontWeight: 600, whiteSpace: 'nowrap', textDecoration: 'none' }}>
              {row.link.label}
            </a>
          )}
        </span>
        {valueIsNode ? (
          <span style={{ flexShrink: 0 }}>{row.value}</span>
        ) : (
          <span style={{
            color, fontWeight: row.bold ? 700 : 400,
            fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap', flexShrink: 0,
          }}>
            {refusable ? <Refused reason={reason} /> : row.value}
          </span>
        )}
      </div>
      {row.note && (
        <div data-testid={`row-note-${row.id}`} style={{ fontSize: 10.5, color: palette.textMuted, padding: '0 0 6px 15px', lineHeight: 1.45 }}>
          {row.note}
        </div>
      )}
      {row.basis && (
        <div style={{ padding: '0 0 6px 15px' }}>{row.basis}</div>
      )}
    </>
  );
}

/**
 * E-021 (FON-44) — the "Basis" line under the Renovation Budget: what the
 * amount is based on (from recorded data only — see lib/renovationBasis) plus
 * the contingency % when the run carried one. Clicking it opens the existing
 * lineage drawer on `assumption:renovation_budget`.
 */
function RenovationBasisLine({ basis, onTrace }: { basis: RenovationBasis; onTrace: () => void }) {
  return (
    <button
      type="button"
      onClick={onTrace}
      data-testid="renovation-basis"
      data-basis-kind={basis.kind}
      title="Where the renovation budget comes from — click to walk it to its source"
      style={{
        fontSize: 10.5, color: palette.textMuted, lineHeight: 1.45, background: 'none',
        border: 'none', padding: 0, cursor: 'pointer', textAlign: 'left', fontFamily: 'inherit',
      }}
    >
      <span style={{ fontWeight: 600, color: palette.textSecondary }}>Basis</span>
      {' · '}{basis.text}
      {basis.contingency ? ` · ${basis.contingency}` : ''}
      <span style={{ color: palette.linkBlue, fontWeight: 600, marginLeft: 6 }}>Trace →</span>
    </button>
  );
}

// ─────────────────────────────────────────────────────────────────────
// Sources & Uses — balance banner + Uses / Sources tables (Amount / Key / %).
// Worker capital engine sources/uses arrays are the authoritative source.
// ─────────────────────────────────────────────────────────────────────
interface CapitalLine { label: string; amount: number; pct?: number | null; is_total?: boolean }

interface SURow {
  label: string; amount: number | null; total: boolean; kind: ValueKind;
  state: ValueState; note?: string; link?: { label: string; tab: string };
  /** The canonical assumption key the worker says this line IS, when it is one. */
  assumptionKey?: string;
}

/**
 * FON-44 §2 (Sam, 9/11) — *"Working Capital $500K … is shown with the gray
 * Calculated indicator, but Atlas confirms it is stored as an analyst
 * `working_capital` assumption."* It was right: `classifySU` had no case for it
 * and fell through to the catch-all.
 *
 * This MIRRORS the worker's own `_USE_LABEL_ASSUMPTIONS`
 * (`apps/worker/app/engines/capital.py`) — the same exact-label map the capital
 * engine uses to stamp each Sources & Uses line with the assumption it IS —
 * rather than re-deriving the split from a label regex the worker knows
 * nothing about. Add a use line there and it lands here by name.
 *
 * `Closing Costs` is deliberately absent from both: the worker's own comment
 * calls it *"a calculation, not an assumption"*, so it keeps the grey dot.
 */
const SU_LABEL_ASSUMPTION: Record<string, { key: string; note: string }> = {
  'Purchase Price': { key: 'purchase_price', note: 'CAPEX assumption — edit it on Deal Summary' },
  Renovation: { key: 'renovation_budget', note: 'CAPEX assumption — edit the budget on Deal Summary' },
  'Working Capital': { key: 'working_capital', note: 'Analyst assumption, not a calculated line' },
  'Insurance Reserve': { key: 'insurance_reserve', note: 'Analyst assumption, not a calculated line' },
  'Soft Costs': { key: 'soft_costs', note: 'Analyst assumption, not a calculated line. Includes pre-opening costs (hiring, training, launch marketing), for now' },
  Contingency: { key: 'contingency', note: 'Analyst assumption, not a calculated line' },
};

function classifySU(label: string, renoHasContingency: boolean): {
  kind: ValueKind;
  note?: string;
  link?: { label: string; tab: string };
  assumptionKey?: string;
} {
  if (/senior loan|senior debt/i.test(label)) {
    return { kind: 'linked', link: { label: '→ Financing', tab: 'debt' }, note: 'Sized in Financing — CAPEX consumes the result' };
  }
  if (/lender fee|loan fee|loan cost/i.test(label)) return { kind: 'linked', link: { label: '→ Financing', tab: 'debt' } };
  if (/key money/i.test(label)) return { kind: 'linked', link: { label: '→ Partnership', tab: 'partnership' } };
  // The worker's own carve-out (`capital._property_line_input`): once a
  // contingency is folded in, the Renovation line "is no longer the
  // `renovation_budget` assumption — it is this engine's own
  // `renovation_total_usd`". So it is a calculation, and says so.
  if (label === 'Renovation' && renoHasContingency) {
    return { kind: 'calc', note: 'Renovation budget plus contingency — calculated, edit the budget on Deal Summary' };
  }
  const mapped = SU_LABEL_ASSUMPTION[label];
  if (mapped) return { kind: 'input', note: mapped.note, assumptionKey: mapped.key };
  if (/equity/i.test(label)) return { kind: 'calc', note: 'Allocated between sponsor and LP in Partnership' };
  return { kind: 'calc' };
}

/**
 * The provenance badge for a Sources & Uses line that the worker names as an
 * assumption. Reads the state the WORKER reports for that key
 * (`/deals/{id}/assumption_sources`) rather than re-deriving it: a purchase
 * price lifted from the OM badges as document-sourced, a seed or an analyst
 * override as an assumption. With no tag — an older run, or no provider — it
 * falls back to `assumption`, which is what the worker's map already says the
 * line is. It never falls back to `calculated`; that was the bug.
 */
function useSUState(assumptionKey: string | undefined, fallback: ValueState): ValueState {
  const resolved = useSource(assumptionKey);
  if (!assumptionKey) return fallback;
  if (!resolved?.source) return 'assumption';
  return sourceKind(resolved.source) === 'grounded' ? 'document_sourced' : 'assumption';
}

function SourcesUses({
  outputs, money, keys,
}: {
  outputs: import('@/lib/api').EngineOutputsResponse | null;
  money: (v: number | undefined) => ReactNode;
  keys: number | undefined;
}) {
  const wSources = getEngineField<CapitalLine[]>(outputs, 'capital', 'sources') ?? [];
  const wUses = getEngineField<CapitalLine[]>(outputs, 'capital', 'uses') ?? [];
  const renoHasContingency =
    (getEngineField<number>(outputs, 'capital', 'renovation_contingency_usd') ?? 0) > 0;

  const toRows = (lines: CapitalLine[], side: 'uses' | 'sources'): SURow[] =>
    lines.map((l) => {
      const total = !!l.is_total;
      const c = classifySU(l.label, renoHasContingency);
      return {
        label: l.label,
        amount: typeof l.amount === 'number' ? l.amount : null,
        total,
        kind: total ? 'calc' : c.kind,
        state: total ? 'calculated' : kindToState(c.kind),
        note: total ? undefined : c.note,
        link: total ? undefined : c.link,
        assumptionKey: total ? undefined : c.assumptionKey,
      };
    });

  const usesRows = toRows(wUses, 'uses');
  const sourcesRows = toRows(wSources, 'sources');

  const usesTotal = usesRows.find((r) => r.total)?.amount ?? usesRows.reduce((s, r) => s + (r.amount ?? 0), 0);
  const sourcesTotal = sourcesRows.find((r) => r.total)?.amount ?? sourcesRows.reduce((s, r) => s + (r.amount ?? 0), 0);
  const balanced = Math.abs(usesTotal - sourcesTotal) < 1;
  const delta = Math.abs(usesTotal - sourcesTotal);

  const columns: { title: string; rows: SURow[]; footnote: string }[] = [
    { title: 'Uses', rows: usesRows, footnote: 'Renovation appears once, as the total PIP budget including contingency.' },
    { title: 'Sources', rows: sourcesRows, footnote: 'Required equity is the plug — total uses less debt and key money. Partnership decides how it splits.' },
  ];

  const suGrid = 'minmax(150px,1fr) minmax(96px,116px) minmax(66px,86px) minmax(44px,54px)';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Balance banner */}
      <div style={{
        display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap',
        background: balanced ? 'oklch(96.5% 0.03 155)' : 'oklch(96% 0.04 40)',
        border: `1px solid ${balanced ? 'oklch(88% 0.05 155)' : 'oklch(85% 0.07 40)'}`,
        borderRadius: 8, padding: '10px 14px',
      }}>
        <span style={{
          fontSize: 10, fontWeight: 700, letterSpacing: '.05em', textTransform: 'uppercase',
          color: balanced ? 'oklch(40% 0.12 155)' : 'oklch(45% 0.15 40)',
        }}>
          {balanced ? 'In balance' : 'Out of balance'}
        </span>
        <span style={{ fontSize: 12.5, color: palette.ink }}>
          Total sources <b>{money(sourcesTotal)}</b> · total uses <b>{money(usesTotal)}</b>
          {balanced ? ' — sources equal uses' : ` — difference ${fmtCurrency(delta)}`}
        </span>
        <span style={{ fontSize: 11, color: palette.textMuted, marginLeft: 'auto' }}>
          Required equity is the plug — every other line is owned by Investment, Debt or Partnership
        </span>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(420px,1fr))', gap: 14 }}>
        {columns.map((col) => (
          <SectionCard key={col.title}>
            {/* Column header */}
            <div style={{
              display: 'grid', gridTemplateColumns: suGrid, fontSize: 10, fontWeight: 700,
              letterSpacing: '.05em', color: palette.textFaint, textTransform: 'uppercase',
              paddingBottom: 7, borderBottom: `1px solid ${palette.border}`,
            }}>
              <span>{col.title}</span>
              <span style={{ textAlign: 'right' }}>Amount</span>
              <span style={{ textAlign: 'right' }}>/ Key</span>
              <span style={{ textAlign: 'right' }}>%</span>
            </div>
            {col.rows.map((r, i) => (
              <SULineRow
                key={`${r.label}-${i}`}
                row={r}
                grid={suGrid}
                keys={keys}
                columnTotal={col.title === 'Uses' ? usesTotal : sourcesTotal}
              />
            ))}
            {col.rows.length === 0 && (
              <div style={{ fontSize: 12.5, color: palette.textMuted, padding: '10px 0' }}>
                Run the model to populate {col.title.toLowerCase()}.
              </div>
            )}
            <div style={{ fontSize: 11, color: palette.textMuted, marginTop: 9, lineHeight: 1.5 }}>{col.footnote}</div>
          </SectionCard>
        ))}
      </div>
    </div>
  );
}

/** One Sources & Uses line. Its own component so the row can read the worker's
 *  provenance for the assumption it is (FON-44 §2) — one hook, one row. */
function SULineRow({
  row, grid, keys, columnTotal,
}: {
  row: SURow;
  grid: string;
  keys: number | undefined;
  columnTotal: number;
}) {
  const state = useSUState(row.assumptionKey, row.state);
  const perKey = (row.amount != null && keys && keys > 0 && !row.total)
    ? fmtCurrency(row.amount / keys)
    : (row.total ? '' : '—');
  const pct = (row.amount != null && columnTotal)
    ? `${((row.amount / columnTotal) * 100).toFixed(1)}%`
    : '—';
  const color = valueColor(row.total ? 'calc' : row.kind, row.total, false);
  return (
    <div>
      <div style={{
        display: 'grid', gridTemplateColumns: grid, fontSize: 12.5, padding: '6px 0',
        borderBottom: `1px solid ${palette.hairlineRow}`, alignItems: 'center',
      }}>
        <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
          <ProvenanceDot state={state} size={8} />
          <span style={{ color: palette.textSecondary, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {row.label}
          </span>
          {row.link && (
            <a href={`?tab=${row.link.tab}`}
              style={{ fontSize: 10.5, color: palette.linkBlue, cursor: 'pointer', fontWeight: 600, whiteSpace: 'nowrap', textDecoration: 'none' }}>
              {row.link.label}
            </a>
          )}
        </span>
        <span style={{ textAlign: 'right', color, fontWeight: row.total ? 700 : 400, fontVariantNumeric: 'tabular-nums' }}>
          {row.amount != null ? fmtCurrency(row.amount) : '—'}
        </span>
        <span style={{ textAlign: 'right', color: palette.textMuted, fontVariantNumeric: 'tabular-nums' }}>{perKey}</span>
        <span style={{ textAlign: 'right', color: palette.textMuted, fontVariantNumeric: 'tabular-nums' }}>{row.total ? '100.0%' : pct}</span>
      </div>
      {row.note && (
        <div style={{ fontSize: 10.5, color: palette.textMuted, padding: '0 0 6px 15px', lineHeight: 1.45 }}>
          {row.note}
        </div>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────
// Timeline — dated rail + phase bars + hold caption + detail table.
// Data from GET /deals/{id}/engines/timeline (FON-71).
// ─────────────────────────────────────────────────────────────────────
function TimelinePanel({
  timeline, liveMode, holdYears,
}: {
  timeline: TimelineResponse | null;
  liveMode: boolean;
  holdYears: number | undefined;
}) {
  const events = timeline?.events ?? [];
  const pending = !timeline?.close_date;

  const closeMs = timeline?.close_date ? Date.parse(timeline.close_date) : null;
  const exitMs = timeline?.exit_date ? Date.parse(timeline.exit_date) : null;
  const span = (closeMs != null && exitMs != null && exitMs > closeMs) ? exitMs - closeMs : null;
  const pos = (iso: string | null | undefined): number | null => {
    if (span == null || closeMs == null || !iso) return null;
    const t = Date.parse(iso);
    if (Number.isNaN(t)) return null;
    return Math.max(0, Math.min(100, ((t - closeMs) / span) * 100));
  };

  const holdCaption = (!pending && timeline?.close_date && timeline?.exit_date)
    ? `${holdYears != null ? `${holdYears}-year hold` : 'Hold'} · ${fmtLongDate(timeline.close_date)} → ${fmtLongDate(timeline.exit_date)}`
    : 'Set the Acquisition Date on Deal Summary to populate dates';

  // FON-44 §2 — `linked` joined the worker's basis vocabulary so a milestone
  // that CONSUMES an editable Investment assumption (Hotel Purchase is the
  // Acquisition Date itself) stops claiming Fondok calculated it. Anything
  // genuinely arithmetic on that date — the Exit included — stays 'derived'.
  const ownerFor = (basis: string): string => {
    if (basis === 'assumption') return 'CAPEX assumption';
    if (basis === 'linked') return 'Linked from Deal Summary';
    if (basis === 'pending') return 'Awaiting acquisition date';
    return 'Calculated';
  };
  const stateForBasis = (basis: string): ValueState =>
    basis === 'assumption' ? 'assumption'
      : basis === 'linked' ? 'linked'
        : basis === 'pending' ? 'awaiting_data' : 'calculated';

  const phaseColor = (label: string): string =>
    /renov/i.test(label) ? 'oklch(55% 0.12 260)'
      : /ramp/i.test(label) ? 'oklch(65% 0.09 200)'
        : /stabil/i.test(label) ? 'oklch(55% 0.11 155)'
          : 'oklch(55% 0.11 155)';

  // Phase bars: any event carrying a positive duration that we can place on the
  // acquisition→exit span, plus a full-width "Total hold" bar.
  const phases = events
    .filter((e) => (e.duration_months ?? 0) > 0 && e.start && e.finish)
    .map((e) => {
      const left = pos(e.start);
      const right = pos(e.finish);
      return {
        label: e.event,
        left: left != null ? `${left}%` : '0%',
        width: (left != null && right != null) ? `${Math.max(2, right - left)}%` : '2%',
        bg: phaseColor(e.event),
        duration: `${e.duration_months} months`,
      };
    });
  if (span != null) {
    phases.push({ label: 'Total hold', left: '0%', width: '100%', bg: '#c9c8c2', duration: holdYears != null ? `${holdYears} years` : '' });
  }

  const railCols = `repeat(${Math.max(1, events.length)},minmax(0,1fr))`;
  const detailGrid = 'minmax(180px,1.3fr) minmax(120px,.9fr) minmax(110px,.8fr) minmax(220px,1.4fr)';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Rail card */}
      <SectionCard title="Transaction Timeline" note={holdCaption} bodyStyle={{ padding: '18px 20px' }}>
        {events.length === 0 ? (
          <p style={{ fontSize: 12.5, color: palette.textMuted, paddingTop: 10 }}>
            {liveMode ? 'Run the model to build the timeline.' : 'Timeline is available on live deals.'}
          </p>
        ) : (
          <div style={{ marginTop: 14 }}>
            {/* Milestone rail */}
            <div style={{ display: 'grid', gridTemplateColumns: railCols, position: 'relative' }}>
              <div style={{ position: 'absolute', left: '6%', right: '6%', top: 5, height: 2, background: palette.border }} />
              {events.map((m, i) => (
                <div key={`${m.event}-${i}`} style={{
                  position: 'relative', display: 'flex', flexDirection: 'column', alignItems: 'center',
                  gap: 6, padding: '0 4px', textAlign: 'center',
                }}>
                  <ProvenanceDot state={stateForBasis(m.basis)} size={12}
                    style={{ boxShadow: '0 0 0 2px #fff, 0 0 0 4px #eae9e4', zIndex: 1 }} />
                  <span style={{ fontSize: 12.5, fontWeight: 700, color: palette.ink, fontVariantNumeric: 'tabular-nums' }}>
                    {fmtISODate(m.start ?? m.finish)}
                  </span>
                  <span style={{ fontSize: 11.5, color: palette.textSecondary, lineHeight: 1.35 }}>{m.event}</span>
                  <span style={{ fontSize: 10.5, color: palette.textFaint }}>
                    {(m.duration_months ?? 0) > 0 ? `${m.duration_months} months` : ''}
                  </span>
                </div>
              ))}
            </div>
            {/* Phase bars */}
            {phases.length > 0 && (
              <div style={{ marginTop: 20, display: 'flex', flexDirection: 'column', gap: 7 }}>
                {phases.map((p, i) => (
                  <div key={`${p.label}-${i}`} style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                    <span style={{ width: 132, fontSize: 11.5, color: palette.textSecondary, flexShrink: 0 }}>{p.label}</span>
                    <span style={{ flex: 1, height: 9, background: '#f3f2ee', borderRadius: 5, position: 'relative', overflow: 'hidden' }}>
                      <span style={{ position: 'absolute', left: p.left, width: p.width, top: 0, bottom: 0, background: p.bg, borderRadius: 5 }} />
                    </span>
                    <span style={{ width: 96, textAlign: 'right', fontSize: 11.5, color: palette.hoverInk, fontVariantNumeric: 'tabular-nums', flexShrink: 0 }}>
                      {p.duration}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </SectionCard>

      {/* Detail table */}
      {events.length > 0 && (
        <SectionCard>
          <div style={{
            display: 'grid', gridTemplateColumns: detailGrid, fontSize: 10, fontWeight: 700,
            letterSpacing: '.05em', color: palette.textFaint, textTransform: 'uppercase',
            paddingBottom: 7, borderBottom: `1px solid ${palette.border}`,
          }}>
            <span>Milestone</span><span>Date</span><span>Duration</span><span>Owned by</span>
          </div>
          {events.map((r, i) => {
            const isDebt = /loan|debt|refi/i.test(r.event);
            return (
              <div key={`${r.event}-${i}`} style={{
                display: 'grid', gridTemplateColumns: detailGrid, fontSize: 12.5, padding: '7px 0',
                borderBottom: `1px solid ${palette.hairlineRow}`, alignItems: 'center',
              }}>
                <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
                  <ProvenanceDot state={isDebt ? 'linked' : stateForBasis(r.basis)} size={8} />
                  <span style={{ color: palette.ink, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.event}</span>
                </span>
                <span style={{ color: palette.ink, fontVariantNumeric: 'tabular-nums' }}>{fmtISODate(r.start ?? r.finish)}</span>
                <span style={{ color: palette.textSecondary, fontVariantNumeric: 'tabular-nums' }}>
                  {(r.duration_months ?? 0) > 0 ? `${r.duration_months} months` : '—'}
                </span>
                <span style={{ color: palette.textMuted, display: 'flex', alignItems: 'center', gap: 8 }}>
                  {isDebt ? 'Linked from Financing' : ownerFor(r.basis)}
                  {isDebt && (
                    <a href="?tab=debt" style={{ color: palette.linkBlue, cursor: 'pointer', fontWeight: 600, textDecoration: 'none' }}>Open Financing →</a>
                  )}
                </span>
              </div>
            );
          })}
        </SectionCard>
      )}
      {pending && events.length > 0 && (
        <p style={{ fontSize: 11, color: palette.textMuted }}>
          Set the Acquisition Date on Deal Summary to populate dates.
        </p>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────
// Inline editors + date/format helpers.
// ─────────────────────────────────────────────────────────────────────

/**
 * An editable transaction-assumption cell. Shows the value with the canonical
 * blue dotted-underline (editable) affordance; on click it becomes an input +
 * navy Save button. On save it hands the parsed number back to onSave (which
 * PATCHes field_overrides + re-runs). Read-only when not live.
 */
function AssumptionField({
  value, format, toDraft, parse, onSave, editable, unit, suffix, width = 'w-32', color, bold,
  noteKey, testId,
}: {
  value: number | undefined;
  format: (v: number) => string;
  toDraft: (v: number) => string;
  parse: (s: string) => number | null;
  onSave: (v: number, note: string) => void | Promise<void>;
  editable: boolean;
  /** How the persisted value is stored — drives the no-op comparison. */
  unit: FieldUnit;
  suffix?: string;
  width?: string;
  color?: string;
  bold?: boolean;
  /** FON-74 — the `field_overrides` key this editor writes. Given, the editor
   *  demands a justification for any key that routes into engine input. */
  noteKey?: string;
  testId?: string;
}) {
  const ed = useInlineEdit<number>({
    current: value ?? null, unit, parse, onSave, toDraft,
    requireNote: !!noteKey && requiresNote(noteKey),
  });
  const display = value != null ? format(value) : '—';
  const textColor = color ?? palette.ink;

  if (!editable) {
    return <span style={{ color: textColor, fontWeight: bold ? 700 : 400, fontVariantNumeric: 'tabular-nums' }}>{display}</span>;
  }
  if (!ed.editing) {
    return (
      <span style={{
        color: textColor, fontWeight: bold ? 700 : 500, fontVariantNumeric: 'tabular-nums',
        textDecoration: 'underline dotted', cursor: 'pointer',
      }}
        onClick={() => ed.start()}
        title={`Click to change — ${TAB_LABEL.investment} owns this assumption`}>
        {display}
      </span>
    );
  }
  return (
    <span ref={ed.containerRef} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      <input
        type="number" value={ed.draft} autoFocus disabled={ed.saving}
        onChange={(e) => ed.setDraft(e.target.value)}
        onKeyDown={ed.onKeyDown}
        className={cn(width)}
        style={{ ...inlineEditInputStyle, textAlign: 'right' }}
      />
      {suffix && <span style={{ fontSize: 11, color: palette.textMuted }}>{suffix}</span>}
      <InlineEditControls
        onSave={() => void ed.submit()}
        onCancel={ed.cancel}
        saving={ed.saving}
        note={ed.requireNote ? ed.note : undefined}
        onNote={ed.requireNote ? ed.setNote : undefined}
        noteTestId={ed.requireNote && testId ? `${testId}-note` : undefined}
      />
    </span>
  );
}

/** Whole months from `fromIso` to `toIso` (both ISO dates), or null. The
 *  worker builds every timeline date by adding whole months to the close date
 *  (`timeline._add_months`), so this reads its offset back exactly. */
function monthsBetween(fromIso: string | null | undefined, toIso: string | null | undefined): number | null {
  const a = fromIso ? /^(\d{4})-(\d{2})-(\d{2})/.exec(fromIso) : null;
  const b = toIso ? /^(\d{4})-(\d{2})-(\d{2})/.exec(toIso) : null;
  if (!a || !b) return null;
  const months = (Number(b[1]) - Number(a[1])) * 12 + (Number(b[2]) - Number(a[2]));
  return months >= 0 ? months : null;
}

/** A numeric `field_overrides` entry (envelope or legacy scalar), or undefined. */
function numericOverride(overrides: Record<string, unknown>, key: string): number | undefined {
  const v = overrideScalar(overrides, key);
  if (v == null || v === '') return undefined;
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) ? n : undefined;
}

/** Format an ISO date (YYYY-MM-DD) as M/D/YYYY without a timezone shift. */
function fmtISODate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return '—';
  return `${Number(m[2])}/${Number(m[3])}/${m[1]}`;
}

/** Format an ISO date as "Mon D, YYYY" (the canonical caption format). */
function fmtLongDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return '—';
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return `${months[Number(m[2]) - 1]} ${Number(m[3])}, ${m[1]}`;
}

/**
 * Inline keys override — the analyst escape hatch when the OM key count was
 * wrong. Read-only when there is no worker connection (mock data flow).
 */
function KeysOverride({
  dealId, currentKeys, onSaved, afterSave = 'manual',
}: {
  dealId: string;
  currentKeys: number | null | undefined;
  onSaved: () => void;
  /** What happens after the save: the caller re-runs the model (`rerun`),
   *  the run still needs a purchase price (`needs-price`), or the analyst
   *  re-runs when ready (`manual`, the Deal Summary row). */
  afterSave?: 'rerun' | 'needs-price' | 'manual';
}) {
  const { toast } = useToast();
  const editable = isWorkerConnected() && !/^\d+$/.test(dealId) && dealId.length > 0;
  const display = currentKeys != null ? String(currentKeys) : '—';
  const ed = useInlineEdit<number>({
    current: currentKeys ?? null,
    unit: 'count',
    parse: (s) => {
      const n = Number.parseInt(s, 10);
      return Number.isFinite(n) && n > 0 ? n : null;
    },
    toDraft: (v) => String(v),
    invalidMessage: 'Enter a positive whole number for room count.',
    onSave: async (parsed) => {
      try {
        await api.deals.update(dealId, { keys: parsed });
        toast(afterSave === 'rerun'
          ? `Room count saved: ${parsed} keys — re-running the model…`
          : afterSave === 'needs-price'
            ? `Room count saved: ${parsed} keys — enter the purchase price to run the model.`
            : `Room count saved: ${parsed} keys. Re-run engines to recompute.`, { type: 'success' });
        onSaved();
      } catch (err) {

        toast(`Couldn’t save the room count — ${workerErrorMessage(err)}`, { type: 'error' });
      }
    },
  });

  if (!editable) {
    return <span style={{ color: prov.green, fontVariantNumeric: 'tabular-nums' }}>{display}</span>;
  }
  if (!ed.editing) {
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
        <span style={{ color: prov.green, fontVariantNumeric: 'tabular-nums' }}>{display}</span>
        <button type="button" aria-label="Override room count" title="Override room count"
          onClick={() => ed.start()}
          style={{ background: 'none', border: 'none', color: palette.textFaint, cursor: 'pointer' }}>
          <Pencil className="w-3 h-3" />
        </button>
      </span>
    );
  }
  return (
    <span ref={ed.containerRef} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      <input
        type="number" min={1} value={ed.draft} autoFocus disabled={ed.saving}
        onChange={(e) => ed.setDraft(e.target.value)}
        onKeyDown={ed.onKeyDown}
        style={{ ...inlineEditInputStyle, width: 80 }}
      />
      <InlineEditControls onSave={() => void ed.submit()} onCancel={ed.cancel} saving={ed.saving} />
    </span>
  );
}

/** Document statuses that mean "still being read" (useDocuments' in-flight set). */
const DOC_IN_FLIGHT = new Set(['PARSING', 'UPLOADED', 'CLASSIFYING', 'EXTRACTING', 'PROCESSING']);

/** What the Data Room can honestly say about an OM right now. */
type OmState =
  | 'unknown'      // the list has not loaded yet
  | 'error'        // the list fetch failed — say nothing about the OM
  | 'reading'      // an OM (or an unclassified doc) is still being read
  | 'extracted'    // an OM has been read
  | 'unreadable'   // OM docs exist but none could be read
  | 'none';        // the list loaded and holds no OM

function useOmState(dealId: string): { state: OmState; retry: () => void } {
  const { documents, settled, error, refresh } = useDocuments(dealId);
  const refreshProvenance = useProvenanceRefresh();
  const oms = documents.filter((d) => (d.doc_type ?? '').toUpperCase() === 'OM');
  const omExtractedCount = oms.filter((d) => d.status === 'EXTRACTED').length;
  // An OM that finishes extracting may carry an asking price: re-read the
  // deal's sources so the pre-fill and its "OM · p.N" badge appear without a
  // reload (and the caption stops saying the OM states none).
  const prevExtracted = useRef<number | null>(null);
  useEffect(() => {
    if (prevExtracted.current !== null && omExtractedCount > prevExtracted.current) refreshProvenance();
    prevExtracted.current = omExtractedCount;
  }, [omExtractedCount, refreshProvenance]);

  let state: OmState;
  if (error) state = 'error';
  else if (!settled) state = 'unknown';
  else if (oms.some((d) => DOC_IN_FLIGHT.has(d.status))) state = 'reading';
  else if (omExtractedCount > 0) state = 'extracted';
  else if (oms.length > 0) state = 'unreadable';
  // A document not yet classified may still turn out to be the OM.
  else if (documents.some((d) => !d.doc_type && DOC_IN_FLIGHT.has(d.status))) state = 'reading';
  else state = 'none';
  return { state, retry: refresh };
}

/** A Run button that cannot start a second run while its first is in flight. */
function RunButton({ label, onRun, inFlight }: {
  label: string;
  onRun: () => Promise<void> | void;
  /** The tab's run is in progress (kickoff through the last poll). `onRun`
   *  resolves at the kickoff, so the local flag alone would re-enable the
   *  button while the run is still going and let a second click start a
   *  second full run. */
  inFlight: boolean;
}) {
  const [kicking, setKicking] = useState(false);
  const running = kicking || inFlight;
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);
  return (
    <Button
      variant="primary"
      size="sm"
      className="mt-4"
      disabled={running}
      onClick={async () => {
        if (running) return;
        setKicking(true);
        try { await onRun(); } finally { if (mounted.current) setKicking(false); }
      }}
    >
      {running ? 'Running…' : label}
    </Button>
  );
}

function DataRoomError({ onRetry }: { onRetry: () => void }) {
  return (
    <span>
      Couldn&apos;t load the Data Room, so whether an OM is on file is unknown.{' '}
      <button type="button" onClick={onRetry} className="underline font-medium">Retry</button>
    </span>
  );
}

/**
 * W5 "price" — what CAPEX shows when the capital engine has no output.
 *
 *  - Refused for a missing identity input (`missing_identity_inputs`): the
 *    Deal Summary inputs themselves — Purchase Price (the shared editor,
 *    pre-filled from the OM's stated asking price when there is one) and Keys
 *    when the worker says it is missing too. Before this the only price
 *    editor sat inside the summary that cannot render without a price.
 *  - The Data Room loaded and holds no OM: the "Upload an OM" card.
 *  - Otherwise (not run yet, another failure, or the Data Room could not be
 *    read): the failure's own sentence — never a claim about the OM that the
 *    document list has not made.
 *
 * Every Run button starts the real model run, once, and is hidden on a deal
 * that cannot run (a sample / offline deal).
 */
function CapitalUnavailable({
  dealId, capitalRow, overrides, dealKeys, editable, onSaved, onRun, runner, runInFlight,
}: {
  dealId: string;
  capitalRow: EngineOutputResponse | undefined;
  overrides: Record<string, unknown>;
  dealKeys: number | null;
  editable: boolean;
  onSaved: () => void;
  onRun: () => Promise<void> | void;
  /** The tab's run-all hook — the price editor runs through it too, so every
   *  Run button here sees a save-triggered run as in flight. */
  runner: PurchasePriceRunner;
  runInFlight: boolean;
}) {
  const missing = missingIdentityInputs(capitalRow);
  // Mounted only in this state, so a deal whose model ran never lists its
  // documents from here.
  const om = useOmState(dealId);

  if (missing) {
    return (
      <IdentityInputsCard
        dealId={dealId}
        missing={missing}
        message={capitalRow?.failure?.message ?? null}
        overrides={overrides}
        dealKeys={dealKeys}
        om={om}
        editable={editable}
        onSaved={onSaved}
        onRun={onRun}
        runner={runner}
        runInFlight={runInFlight}
      />
    );
  }

  if (om.state === 'none') {
    return (
      <Card className="p-16 text-center">
        <div className="w-12 h-12 rounded-lg bg-ink-300/20 flex items-center justify-center mx-auto mb-4">
          <Briefcase size={20} className="text-ink-400" />
        </div>
        <h3 className="text-[15px] font-semibold text-ink-900">Investment Engine unavailable</h3>
        <p className="text-[12.5px] text-ink-500 mt-1 max-w-md mx-auto leading-relaxed">
          Upload an <span className="font-medium">Offering Memorandum</span> (the broker&apos;s pitch deck) into
          the Data Room and we&apos;ll populate the investment summary automatically.
        </p>
        {editable && <RunButton label="Run Investment Engine" onRun={onRun} inFlight={runInFlight} />}
      </Card>
    );
  }

  const why = capitalRow?.status === 'failed'
    ? (capitalRow.failure?.message ?? capitalRow.error ?? 'The capital engine failed on the last run.')
    : 'The model has not been run on this deal yet.';
  return (
    <Card className="p-16 text-center" data-testid="capital-not-run-card">
      <div className="w-12 h-12 rounded-lg bg-ink-300/20 flex items-center justify-center mx-auto mb-4">
        <Briefcase size={20} className="text-ink-400" />
      </div>
      <h3 className="text-[15px] font-semibold text-ink-900">No investment summary yet</h3>
      <p className="text-[12.5px] text-ink-500 mt-1 max-w-md mx-auto leading-relaxed">{why}</p>
      {om.state === 'error' && (
        <p className="text-[12px] text-ink-500 mt-2 max-w-md mx-auto"><DataRoomError onRetry={om.retry} /></p>
      )}
      {editable && <RunButton label="Run Investment Engine" onRun={onRun} inFlight={runInFlight} />}
    </Card>
  );
}

function IdentityInputsCard({
  dealId, missing, message, overrides, dealKeys, om, editable, onSaved, onRun, runner, runInFlight,
}: {
  dealId: string;
  missing: string[];
  message: string | null;
  overrides: Record<string, unknown>;
  dealKeys: number | null;
  om: { state: OmState; retry: () => void };
  editable: boolean;
  onSaved: () => void;
  onRun: () => Promise<void> | void;
  runner: PurchasePriceRunner;
  runInFlight: boolean;
}) {
  const priceSource = useSource('purchase_price');
  const price = resolvePurchasePrice({ overrides, enginePrice: undefined, resolved: priceSource });
  // Only what the worker said is missing: keys the loader resolves from the
  // OM (the row is null) are not asked for again. A count saved since the
  // refusal counts as entered.
  const keysMissing = missing.includes('keys') && !(dealKeys != null && dealKeys > 0);
  const priceCaption: ReactNode = price.source === 'om_broker'
    ? `The OM states this asking price${price.page != null ? ` (p. ${price.page})` : ''}. Run the model to use it, or enter your own.`
    : price.source === 'deal_row'
      ? 'The deal record carries this price. Run the model to use it, or enter your own.'
      : price.source === 'analyst_override'
        ? 'Your saved price.'
        : {
          unknown: null,
          error: <DataRoomError onRetry={om.retry} />,
          reading: 'The OM is still being read — if it states an asking price, it will fill in here.',
          extracted: "The OM doesn't state a purchase price.",
          unreadable: 'The OM could not be read — enter the price, or re-run its extraction in the Data Room.',
          none: 'No Offering Memorandum is in the Data Room — enter the price, or upload an OM that states one.',
        }[om.state];
  // A run can only succeed once both identity inputs resolve.
  const runnable = price.value !== undefined && !keysMissing;
  const rowLabel: CSSProperties = { fontSize: 12.5, color: palette.textSecondary };
  return (
    <SectionCard title="Deal inputs needed" style={{ marginBottom: 14 }}>
      <div data-testid="identity-inputs-card">
        <p style={{ fontSize: 12.5, color: palette.textMuted, margin: '0 0 12px', lineHeight: 1.5 }}>
          The model needs the deal&apos;s {missing.length > 1 ? 'key count and purchase price' : missing[0] === 'keys' ? 'key count' : 'purchase price'} before
          it can build the investment summary — it never substitutes a placeholder.
          {message ? <span style={{ display: 'block', marginTop: 4 }}>{message}</span> : null}
        </p>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, padding: '8px 0', borderBottom: `1px solid ${palette.hairlineRow}` }}>
          <span style={rowLabel}>Purchase Price</span>
          <PurchasePriceField dealId={dealId} overrides={overrides} enginePrice={undefined}
            editable={editable} onSaved={onSaved} runAfterSave={!keysMissing} runner={runner}
            emptyLabel="Enter purchase price" bold />
        </div>
        {priceCaption && (
          <div style={{ fontSize: 11.5, color: palette.textMuted, padding: '4px 0 8px' }}>{priceCaption}</div>
        )}
        {keysMissing && (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, padding: '8px 0', borderBottom: `1px solid ${palette.hairlineRow}` }}>
            <span style={rowLabel}>Keys</span>
            <KeysOverride dealId={dealId} currentKeys={dealKeys} afterSave={price.value !== undefined ? 'rerun' : 'needs-price'}
              onSaved={() => { onSaved(); if (price.value !== undefined) void onRun(); }} />
          </div>
        )}
        {runnable && editable && <RunButton label="Run model" onRun={onRun} inFlight={runInFlight} />}
      </div>
    </SectionCard>
  );
}
