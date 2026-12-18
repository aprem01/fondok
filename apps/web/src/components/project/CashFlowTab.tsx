'use client';
import { useMemo, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useSubTab } from '@/lib/hooks/useSubTab';
import { Activity } from 'lucide-react';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { useEngineRun } from '@/lib/hooks/useEngineRun';
import EngineHeader from './EngineHeader';
import EngineRightRail from './EngineRightRail';
import EngineRunHistory from './EngineRunHistory';
import NoiWarningStrip from './NoiWarningStrip';
import { fmtCurrency, fmtMillions, fmtPct, cn } from '@/lib/format';
import { TAB_LABEL } from '@/lib/projectTabs';
import { EXIT_SCHEDULE_ANCHOR_ID, RETURNS_VIEWS, returnsHref } from '@/lib/returnsSection';
import { EXIT_SCHEDULE_TITLE } from '@/lib/engines/returns';
import { NOI_BEFORE_RESERVE_DEFINITION, NOI_BEFORE_RESERVE_LABEL } from '@/lib/engines/noi';
import { getEngineField, useEngineOutputs, refreshEngineOutputs } from '@/lib/hooks/useEngineOutputs';
import { partnershipIrrTimingNote, type WaterfallPeriod } from '@/lib/partnershipTiming';
import { EngineFailuresBanner, TAB_OWNED_ENGINES, engineFailures } from './EngineFailuresBanner';
import { EngineOutputsError } from './EngineOutputsError';
import { useFlash } from '@/lib/hooks/useFlash';
import { IntroCard } from '@/components/help/IntroCard';
import {
  StatementTable,
  KpiTile,
  SectionCard,
  SubTabNav,
  ProvenanceDot,
  palette,
  prov,
  type StatementRow,
  type StatementCell,
} from '@/components/design';
import type {
  CashFlowStatementOutput,
  CashFlowStatementLine,
  ValueState,
} from '@/lib/api';
import {
  buildSummary,
  cumulativeLevered,
  hasCashFlowStatement,
  lineByLabel,
  periodHeaders,
  rowState,
  type CashFlowKpi,
  type CashFlowBridgeRow,
} from './cashFlowStatement';

// FON-59 #4 — the sub-tab *id* is the URL slug (`?tab=cash-flow&sub=…`); the
// label is display only.
const SUB_TABS = [
  { id: 'summary', label: 'Summary' },
  { id: 'unlevered', label: 'Unlevered' },
  { id: 'levered-equity', label: 'Levered / Equity' },
] as const;
type SubTab = (typeof SUB_TABS)[number]['id'];
const SUB_TAB_IDS = SUB_TABS.map((t) => t.id) as readonly SubTab[];

// Per-sub-tab caption, right-aligned on the sub-tab row (Cash Flow Tab.dc.html
// `subTabCaption`).
function subTabCaption(tab: SubTab): string {
  if (tab === 'summary') return 'What the deal returns to equity, and when';
  if (tab === 'unlevered') return 'Property cash flow before financing';
  return 'How debt, refinance and exit reach equity';
}

// KPI tile labels — canonical casing (Cash Flow Tab.dc.html `summary`): sentence
// case, not the title-case the view-model emits. DISPLAY-ONLY: the view-model
// label (`buildSummary`) is still the lookup key everywhere.
// FON-67 (Sam, 2026-09-09) — the Σ levered[1..] tile is labelled
// "Net Cash Flow to Equity (Hold Period)" (Sam's wording, kept title-case).
const KPI_LABEL_CANONICAL: Record<string, string> = {
  'Total Equity Invested': 'Total equity invested',
  'Operating Cash Flow to Equity': 'Operating cash flow to equity',
  'Net Refinance Proceeds': 'Net refinance proceeds',
  'Net Exit Proceeds': 'Net exit proceeds',
  'Total Cash Returned to Equity': 'Net Cash Flow to Equity (Hold Period)',
};

// Statement row labels — canonical strings (Cash Flow Tab.dc.html `renderVals`).
// This is a DISPLAY-ONLY relabel: the row's provenance dot, footing and every
// ``lineByLabel`` lookup keep using the worker's original ``line.label`` (only
// the visible text changes), so no engine value or reconciliation moves.
//
// FON-59 #1 / FON-67 #2 — the NOI row keeps its basis qualifier rather than
// shortening to a bare "NOI": this statement shows the before-reserve NOI and
// the reserve on the next line, which is exactly the pair Sam asked to be able
// to tell apart. FON-67 #3 — that reserve row is the recurring FF&E reserve
// AND the capital plan's CapEx, so it says both.
const STATEMENT_LABEL_CANONICAL: Record<string, string> = {
  // (The worker's "NOI (before FF&E reserve)" row is deliberately absent —
  // it passes through unshortened.)
  'FF&E Reserve': 'FF&E Reserve / CapEx',
  // Canonical refinance split (Cash Flow Tab.dc.html) — display in the
  // prototype's sentence case; the worker keeps Title-case labels for footing +
  // provenance keys and the buildSummary/footnote lookups.
  'Refinance Proceeds': 'Refinance proceeds',
  'Existing Debt Payoff': 'Existing debt payoff',
  'Refinance Fees': 'Refinance fees',
  'Net Refinance Cash-Out': 'Net refinance cash-out',
};

// The Data Key legend is mounted ONCE at the page level (page.tsx renders
// <DataKey/> under the tab bar for every tab), so this tab shows no legend of
// its own — only the per-row ProvenanceDots the StatementTable draws.

// The 4 cross-tab link chips on the output-only banner (Cash Flow Tab.dc.html
// banner). Tab ids match the project page's ?tab= routing.
//
// FON-67 §1 (Sam, 09-11): "upstream/linked values are read-only AND
// non-clickable … analysts should be able to trace each component upstream."
// Each chip therefore names the SUB-TAB that actually holds the figure Cash
// Flow is echoing — Initial Equity Required is on Investment → Sources & Uses,
// the NOI path is on Financials → Projections, and the proceeds / interest /
// amortization / payoff series is Debt → Debt Schedule.
const CROSS_TAB_LINKS: { label: string; tab: string; sub: string }[] = [
  { label: 'P&L →', tab: 'pl', sub: 'projections' },
  { label: 'CAPEX →', tab: 'investment', sub: 'sources-and-uses' },
  { label: 'Financing →', tab: 'debt', sub: 'debt-schedule' },
  { label: 'Partnership →', tab: 'partnership', sub: 'cash-flows' },
];

function OutputOnlyBanner({ onNavigate }: { onNavigate: (tab: string, sub: string) => void }) {
  return (
    <div className="flex flex-wrap items-center gap-3 bg-ink-300/5 border border-border rounded-md px-3.5 py-2.5 mb-4 text-[11.5px] text-ink-500">
      <span className="text-[10px] font-semibold uppercase tracking-wide text-ink-400 whitespace-nowrap">
        Output only
      </span>
      <span>
        No assumptions are entered here — values flow from {TAB_LABEL.pl}, {TAB_LABEL.investment} and {TAB_LABEL.debt}.
        GP/LP allocation happens in Partnership.
      </span>
      <span className="flex gap-3 ml-auto">
        {CROSS_TAB_LINKS.map((l) => (
          <button
            key={l.tab}
            type="button"
            onClick={() => onNavigate(l.tab, l.sub)}
            className="font-semibold whitespace-nowrap cursor-pointer"
            style={{ color: '#2f4a8c' }}
          >
            {l.label}
          </button>
        ))}
      </span>
    </div>
  );
}

// Render a signed dollar cell: '—' for null, parentheses for negatives.
function cell(v: number | null | undefined): string {
  if (v == null) return '—';
  return v < 0 ? `(${fmtCurrency(-v)})` : fmtCurrency(v);
}

export default function CashFlowTab() {
  // `?tab=cash-flow&sub=<slug>` — one convention, deep-linkable.
  const { sub: tab, setSub: setTab } = useSubTab(SUB_TAB_IDS, 'summary');
  const params = useParams();
  const router = useRouter();
  const dealId = (params?.id as string | undefined) ?? '';
  const [computing, setComputing] = useState(false);
  const { outputs, error: outputsError } = useEngineOutputs(dealId);
  // The same full-chain re-run the stale-run banner posts, for the fallback
  // card below: every engine republishes together, so the statement lands in
  // the same snapshot as the returns already on screen.
  const fullRun = useEngineRun(dealId, 'returns', { runMode: 'all' });
  const rerunAll = fullRun.run;
  const rerunning = fullRun.status === 'running' || fullRun.status === 'queued';

  // The composed cash-flow statement now comes straight from the worker's
  // ``cash_flow`` engine — no in-browser re-derivation.
  const cfOut = getEngineField<CashFlowStatementOutput>(outputs, 'cash_flow');
  const cf = useMemo(() => (hasCashFlowStatement(cfOut) ? cfOut : null), [cfOut]);

  // FON-67 (R-072) — the whole-hold return figures the Summary statement sets
  // beside the year-by-year table. They are the ``returns`` engine's own
  // outputs (levered / unlevered IRR, equity multiple); null renders "—".
  const returns: ReturnsFigures = {
    leveredIrr: getEngineField<number>(outputs, 'returns', 'levered_irr') ?? null,
    unleveredIrr: getEngineField<number>(outputs, 'returns', 'unlevered_irr') ?? null,
    equityMultiple: getEngineField<number>(outputs, 'returns', 'equity_multiple') ?? null,
    // FON-66 — the calendar the partnership waterfall ran on, so the IRR block
    // can say whether the LP / GP distribution rows beside the levered IRR
    // share its monthly timing. Absent on an older run → no sentence.
    waterfallPeriod: getEngineField<WaterfallPeriod>(outputs, 'partnership', 'period') ?? null,
  };

  // Cross-tab navigation for the output-only banner chips — mirrors the project
  // page's ?tab= routing without touching page.tsx.
  const go = (tabId: string, sub?: string) => {
    if (!dealId) return;
    router.push(`/projects/${dealId}?tab=${tabId}${sub ? `&sub=${sub}` : ''}`, { scroll: false });
  };
  // Returns lives on Overview (R-061); every "View Returns →" link builds its
  // URL through `returnsHref` so the Returns Summary view opens and scrolls.
  // FON-67 — this one carries the "Returns by exit year" card's anchor, so
  // the page lands on the table rather than at the top of the section.
  const goReturnsByExitYear = () => {
    if (!dealId) return;
    router.push(returnsHref(dealId, 'returns-summary', EXIT_SCHEDULE_ANCHOR_ID), { scroll: false });
  };
  // B5 — why the LP / GP / Total Distribution rows are empty on this run, if
  // the worker said (the partnership engine's own ``not_applicable`` sentence,
  // else the statement's ``distributions_unavailable``); null otherwise.
  const distributionsUnavailable = cf
    ? distributionsUnavailableReason(cf, outputs?.engines?.partnership)
    : null;

  // Fallback: a deal whose saved run predates the cash-flow statement has none
  // to show — even when Overview and the IC memo already carry returns from
  // that same run. Say exactly that (the stale-run message every tab shares)
  // and offer the one action that fixes it: re-run the model. Never "run the
  // P&L first" — the P&L already ran.
  if (!cf) {
    const hasReturns = returns.leveredIrr != null || returns.equityMultiple != null;
    // D1 / D4 — three different reasons for "no statement", three different
    // cards: the read failed (Retry), an engine failed (the banner names it
    // and the reason), or the model genuinely has not published one.
    const readFailed = outputsError != null && outputs == null;
    // Only the cash-flow engine's own failure is this tab's to report; the
    // page-level banner carries the rest (and skips this one here).
    const ownedFailures = engineFailures(outputs, { only: TAB_OWNED_ENGINES['cash-flow'] });
    return (
      <div className="flex gap-4">
        <div className="flex-1 min-w-0">
          <IntroCard
            dismissKey="cashflow-intro"
            title="The Cash Flow Engine"
            body={
              <>
                What hits the equity investors&apos; pockets each year, after debt service and capex.
                <span className="font-semibold"> Levered</span> = after debt; <span className="font-semibold">unlevered</span> = before debt.
                Distributions, exit proceeds, and the cumulative cash to LPs all live here.
              </>
            }
          />
          <EngineHeader
            name="Cash Flow Engine"
            desc="Computes levered and unlevered cash flow from operations through hold period."
            outputs={['Levered CF', 'Unlevered CF', 'CoC', 'DSCR']}
            dependsOn="P&L · Investment · Debt · Returns"
            dealId={dealId}
            engineName="returns"
            runMode="all"
            onRunStart={() => setComputing(true)}
            onRunComplete={() => setComputing(false)}
          />
          {readFailed ? (
            <EngineOutputsError error={outputsError} onRetry={() => refreshEngineOutputs(dealId)} what="the cash-flow statement" />
          ) : ownedFailures.length > 0 ? (
            <EngineFailuresBanner outputs={outputs} dealId={dealId} engines={TAB_OWNED_ENGINES['cash-flow']} />
          ) : (
          <Card className="p-16 text-center" data-testid="cashflow-not-published">
            <div className="w-12 h-12 rounded-lg bg-ink-300/20 flex items-center justify-center mx-auto mb-4">
              <Activity size={20} className="text-ink-400" />
            </div>
            <h3 className="text-[15px] font-semibold text-ink-900">
              {hasReturns
                ? 'The cash-flow statement was not published by this saved run'
                : 'No cash-flow statement yet'}
            </h3>
            <p className="text-[12.5px] text-ink-500 mt-1 max-w-md mx-auto leading-relaxed">
              {hasReturns
                ? 'This deal’s saved model is older than the current version. Re-run the model to publish the levered and unlevered schedules — the returns already on screen are not wrong.'
                : 'The model has not run on this deal yet. Upload the deal’s documents in the Data Room and the model runs automatically once extraction finishes; you can also run it from the header above.'}
            </p>
            {hasReturns && (
              <Button
                variant="primary"
                size="sm"
                className="mt-4"
                disabled={computing || rerunning}
                onClick={() => { void rerunAll(); }}
              >
                {computing || rerunning ? 'Re-running…' : 'Re-run models'}
              </Button>
            )}
          </Card>
          )}
          <EngineRunHistory dealId={dealId} />
        </div>
        <EngineRightRail />
      </div>
    );
  }

  return (
    <div className="flex gap-4">
      <div className="flex-1 min-w-0">
        <IntroCard
          dismissKey="cashflow-intro"
          title="The Cash Flow Engine"
          body={
            <>
              The operating model converted into property and equity cash flow.
              <span className="font-semibold"> Levered</span> = after debt; <span className="font-semibold">unlevered</span> = before debt.
              Values flow from {TAB_LABEL.pl}, {TAB_LABEL.investment} and {TAB_LABEL.debt} — nothing is entered directly here.
            </>
          }
        />
        <EngineHeader
          name="Cash Flow Engine"
          desc="Computes levered and unlevered cash flow from operations through hold period."
          outputs={['Levered CF', 'Unlevered CF', 'CoC', 'DSCR']}
          dependsOn="P&L · Investment · Debt · Returns"
          complete
          dealId={dealId}
          engineName="returns"
          runMode="all"
          onRunStart={() => setComputing(true)}
          onRunComplete={() => setComputing(false)}
        />

        <OutputOnlyBanner onNavigate={go} />

        {/* FON-63 — negative NOI flows through levered cash flow; same strip as Debt. */}
        <NoiWarningStrip outputs={outputs} />

        <SubTabNav
          className="mb-3"
          items={SUB_TABS.map((t) => ({ id: t.id, label: t.label }))}
          activeId={tab}
          onSelect={(id) => setTab(id as SubTab)}
          caption={subTabCaption(tab)}
        />

        <div className={cn(computing && 'relative pointer-events-none opacity-60')}>
          {tab === 'summary' && (
            <SummaryView
              cf={cf}
              returns={returns}
              distributionsUnavailable={distributionsUnavailable}
              onNavigate={go}
              onViewReturnsByExitYear={goReturnsByExitYear}
            />
          )}
          {tab === 'unlevered' && (
            <CashFlowStatement
              cf={cf}
              section="unlevered"
              title="Unlevered Cash Flow"
              caption="Property level · before financing"
              footnote="Terminal value is shown as its own bridge — gross sale proceeds less selling and disposition costs — rather than folded into a single unexplained exit-year number."
            />
          )}
          {tab === 'levered-equity' && (
            <CashFlowStatement
              cf={cf}
              section="levered"
              title="Levered / Equity Cash Flow"
              caption="After financing · before the partnership waterfall"
              footnote={
                lineByLabel(cf.levered, 'Net Refinance Cash-Out')
                  ? 'Every column foots: at close, unlevered cash flow plus debt proceeds equals the equity required. The refinance is broken into its own line so the net cash-out is traceable rather than appearing as an unexplained spike.'
                  : 'Every column foots: at close, unlevered cash flow plus debt proceeds equals the equity required. This deal has no refinance.'
              }
            />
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

function KpiCard({ kpi }: { kpi: CashFlowKpi }) {
  const flash = useFlash(kpi.value ?? 0);
  // Design KPI tile (Cash Flow Tab.dc.html `summary` cards): #fff · 1px #eae9e4 ·
  // radius 10 · 13/15 padding · 10px/700 eyebrow · 19px/700 tabular value (ink).
  // `value-flash` keeps the on-recompute highlight the light card had.
  return (
    <KpiTile
      className={cn(flash && 'value-flash')}
      label={KPI_LABEL_CANONICAL[kpi.label] ?? kpi.label}
      value={kpi.value == null ? '—' : fmtMillions(kpi.value, 2)}
      sub={kpi.sub}
    />
  );
}

/**
 * "Equity Funding Reference" (Cash Flow Tab.dc.html) — restates the equity
 * funded into the deal, read straight from the worker ``cash_flow`` output
 * (``levered_cash_flow``): the close-period outflow is the initial equity, and
 * any negative operating period is an additional draw. Reference ONLY — this
 * figure is already inside net cash flow to equity (the levered CF at close), so
 * it is shown, never re-added. FON-67 (D3): the additional draws are funded in
 * Partnership as dated pro-rata GP/LP capital calls (by ownership split) that
 * add to unreturned capital — the preferred return accrues on them — so Cash
 * Flow → Partnership → Returns carry ONE treatment of additional equity. When
 * the levered series is absent the rows fall back to awaiting-data em-dashes.
 */
function EquityFundingReference({ cf }: { cf: CashFlowStatementOutput }) {
  const lev = cf.levered_cash_flow ?? [];
  const hasData = lev.length > 0 && typeof lev[0] === 'number';
  const initial = hasData ? lev[0] : null;
  const additional = hasData
    ? lev.slice(1).reduce<number>((s, v) => s + (typeof v === 'number' && v < 0 ? v : 0), 0)
    : null;

  const rows: { label: string; value: number | null; state: ValueState; title: string }[] = [
    {
      label: 'Initial equity required',
      value: initial,
      state: hasData ? 'linked' : 'awaiting_data',
      title:
        'CAPEX → Required equity. Reference only — equity funding is already reflected in net cash flow to equity and is not added again.',
    },
    {
      label: 'Additional equity required',
      value: additional,
      state: hasData ? 'calculated' : 'awaiting_data',
      title:
        'Funded as dated pro-rata GP/LP capital calls in Partnership — the preferred return accrues on them. Reference only — already reflected in net cash flow to equity and not added again.',
    },
  ];

  const valueColor = (state: ValueState, v: number | null): string =>
    v == null ? prov.muted : state === 'linked' ? prov.green : prov.gray;

  return (
    <div
      style={{
        background: '#fff',
        border: '1px solid #eae9e4',
        borderRadius: 10,
        padding: '16px 18px',
        marginTop: 14,
        marginBottom: 14,
      }}
    >
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'baseline',
          gap: 14,
          marginBottom: 8,
          flexWrap: 'wrap',
        }}
      >
        <span
          style={{
            fontSize: 12,
            fontWeight: 700,
            color: '#8a8a86',
            textTransform: 'uppercase',
            letterSpacing: '.03em',
          }}
        >
          Equity Funding Reference
        </span>
        <span style={{ fontSize: 11, color: '#b0afaa' }}>
          Reference only — already reflected in net cash flow to equity, never added again
        </span>
      </div>
      {/* FON-67 (D3) — the ONE treatment of additional equity, stated where the
          reference row lives so it can never be read as a second, unfunded draw. */}
      <div style={{ fontSize: 11.5, color: '#6b6f76', lineHeight: 1.5, marginBottom: 8 }}>
        Additional equity required is funded as dated pro-rata GP/LP capital calls in Partnership — the
        preferred return accrues on them.
      </div>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit,minmax(280px,1fr))',
          gap: '0 32px',
        }}
      >
        {rows.map((r) => (
          <div
            key={r.label}
            title={r.title}
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 12,
              fontSize: 13,
              padding: '7px 0',
              borderBottom: '1px solid #f7f6f3',
            }}
          >
            <span style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
              <ProvenanceDot state={r.state} size={8} />
              <span style={{ color: '#6b6f76' }}>{r.label}</span>
            </span>
            <span style={{ color: valueColor(r.state, r.value), fontVariantNumeric: 'tabular-nums' }}>
              {cell(r.value)}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

function SummaryView({
  cf,
  returns,
  distributionsUnavailable,
  onNavigate,
  onViewReturnsByExitYear,
}: SummaryStatementProps) {
  const { kpis, bridge } = buildSummary(cf);
  const headers = periodHeaders(cf);

  // summaryNote (Cash Flow Tab.dc.html) — the deal-level equity reconciliation
  // sentence, built from the already-composed KPI values (no new math).
  const kpiVal = (label: string) => kpis.find((k) => k.label === label)?.value ?? 0;
  const summaryNote =
    'Net cash flow to equity (hold period) is the canonical deal-level equity cash-flow series: operating cash flow to equity ' +
    fmtMillions(kpiVal('Operating Cash Flow to Equity'), 2) +
    ' + net refinance ' +
    fmtMillions(kpiVal('Net Refinance Proceeds'), 2) +
    ' + net exit ' +
    fmtMillions(kpiVal('Net Exit Proceeds'), 2) +
    ' = ' +
    fmtMillions(kpiVal('Total Cash Returned to Equity'), 2) +
    '. Partnership allocates this cash between GP and LP; Returns calculates performance from the resulting cash flows.';

  return (
    <>
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3 mb-4">
        {kpis.map((k) => (
          <KpiCard key={k.label} kpi={k} />
        ))}
      </div>

      {/* FON-67 (R-072) — the full year-by-year statement sits FIRST: property
          P&L lines, debt, equity cash flow and the partner distributions in one
          grid, with the whole-hold IRR figures beside it. The Bridge below is
          the three-line reconciliation of the same series. */}
      <SummaryStatement
        cf={cf}
        returns={returns}
        distributionsUnavailable={distributionsUnavailable}
        onNavigate={onNavigate}
        onViewReturnsByExitYear={onViewReturnsByExitYear}
      />

      <SectionCard
        variant="title"
        title="Cash Flow Bridge"
        note="Property cash flow → financing → equity"
        style={{ marginTop: 14 }}
      >
        <StatementTable
          lineItemHeader="LINE ITEM"
          columns={headers}
          gridTemplateColumns={statementGridCols(headers.length)}
          rows={bridgeRows(bridge, headers.length)}
          footnote="Every column foots: property cash flow plus financing equals net cash flow to equity. Net cash flow to equity is the canonical deal-level equity cash-flow series — Partnership allocates it between GP and LP; Returns calculates performance from it."
        />
      </SectionCard>

      <EquityFundingReference cf={cf} />

      <div
        style={{
          background: '#fbfbf9',
          border: '1px solid #eae9e4',
          borderRadius: 10,
          padding: '14px 18px',
          fontSize: 11.5,
          color: '#6b6f76',
          lineHeight: 1.55,
        }}
      >
        {summaryNote}
      </div>
    </>
  );
}

// ── Summary statement (FON-67 / R-072) ──────────────────────────────────────
// Sam's tester saw only the two Bridge lines on the Summary and asked for
// "P&L, debt, equity distributions, NOI and IRR by year visible together".
// This grid reads the worker's statement lines BY LABEL from the three
// ``cash_flow`` sections — nothing is re-derived in the browser except the
// cumulative levered cash flow, which is labelled "calculated" — and sets the
// whole-hold IRR / equity multiple from the ``returns`` engine beside it,
// once. IRR by exit year IS an engine output (FON-118, ``returns.exit_schedule``)
// but it lives on Returns → Returns Summary → "Returns by exit year"; the
// footnote links there instead of restating a per-column IRR here.
//
// FON-67 (Sam, 2026-11-11) — the three distribution rows read "—" on a deal
// whose partnership engine reported ``not_applicable`` (B5: no partnership
// terms on the deal, so the waterfall never ran). The worker says why in
// ``cash_flow.distributions_unavailable``; the rows carry that reason and a
// note under the table links to Partnership → Waterfall, where the terms are
// entered. Never "not emitted" when the engine told us the real reason.

/** Whole-hold return figures from the ``returns`` engine (null → "—"). */
interface ReturnsFigures {
  leveredIrr: number | null;
  unleveredIrr: number | null;
  equityMultiple: number | null;
  /** FON-66 — the partnership engine's ``period`` (null when the run has none). */
  waterfallPeriod?: WaterfallPeriod | null;
}

/** Where the Partnership terms are entered (GP / LP split, preferred return,
 *  promote tiers) — the Waterfall sub-tab, the same target the Partnership
 *  tab's own "Partnership terms" banner opens. */
const PARTNERSHIP_TERMS_LINK = { tab: 'partnership', sub: 'waterfall' } as const;

/** The Returns view that holds the FON-118 schedule by exit year. */
const RETURNS_SUMMARY_LABEL =
  RETURNS_VIEWS.find((v) => v.id === 'returns-summary')?.label ?? 'Returns Summary';

/** The sentence the distribution rows and their note carry when the waterfall
 *  did not run. Prefers the partnership engine row's own ``not_applicable``
 *  message (it names what is missing / half-entered), else the cash-flow
 *  statement's ``distributions_unavailable``. ``null`` when lines were emitted
 *  or no reason is known (the rows then read "not emitted", as before). */
/** FON-66 review — the worker withheld the distribution rows because the
 *  waterfall's LP + GP flows did not tie to Net Cash Flow to Equity by deal
 *  year (its reason starts with this prefix). The waterfall DID run, so the
 *  note must not send the user to enter partnership terms. */
export const DISTRIBUTIONS_WITHHELD_PREFIX = 'partner distributions withheld:';

export function isDistributionsWithheld(reason: string | null | undefined): boolean {
  return typeof reason === 'string' && reason.startsWith(DISTRIBUTIONS_WITHHELD_PREFIX);
}

function distributionsUnavailableReason(
  cf: CashFlowStatementOutput,
  partnershipRow: { status?: string; not_applicable?: { message?: string } | null } | undefined,
): string | null {
  if ((cf.distributions ?? []).length > 0) return null;
  const fromRow =
    partnershipRow?.status === 'not_applicable' ? partnershipRow.not_applicable?.message : undefined;
  const reason = fromRow || cf.distributions_unavailable;
  return reason ? String(reason) : null;
}

interface SummaryRowSpec {
  section: 'unlevered' | 'levered' | 'distributions';
  /** Worker labels this row reads — first match wins (a run from before the
   *  NOI basis relabel still carries "Net Operating Income"). */
  labels: string[];
  /** Label shown when the engine emitted none of ``labels`` (the row then
   *  reads "—" in every period so the gap is visible, never zero). */
  display: string;
  /** Hover text for the row label when the worker line carries no note —
   *  a one-line basis definition (FON-44). */
  title?: string;
  /** Visible secondary line under the label — the same definition in plain
   *  sight, not only on hover (FON-44 / FON-82, Sam 2026-11-16). */
  sub?: string;
  /** Emphasised bottom line (the worker's ``calc`` rows). */
  total?: boolean;
  /** Deal-conditional worker line (refinance, junior debt, key money, deferred
   *  capital held at close): shown only when the engine emitted it. */
  optional?: boolean;
}

/** Row order mirrors the worker's own statement: property → debt → equity →
 *  distributions. Every ``labels`` entry is a label ``cash_flow.py`` emits. */
const SUMMARY_ROWS: SummaryRowSpec[] = [
  // Property (unlevered)
  { section: 'unlevered', labels: ['Acquisition Uses at Close'], display: 'Acquisition Uses at Close' },
  { section: 'unlevered', labels: ['Deferred Capital Held at Close'], display: 'Deferred Capital Held at Close', optional: true },
  // FON-44 / FON-82 — the headline NOI states its basis in plain sight under the
  // label (and on hover); Methodology has the full definition.
  { section: 'unlevered', labels: ['NOI (before FF&E reserve)', 'Net Operating Income'], display: 'NOI (before FF&E reserve)', title: NOI_BEFORE_RESERVE_DEFINITION, sub: NOI_BEFORE_RESERVE_DEFINITION },
  { section: 'unlevered', labels: ['FF&E Reserve'], display: 'FF&E Reserve / CapEx' },
  { section: 'unlevered', labels: ['Deferred Capital Deployed'], display: 'Deferred Capital Deployed' },
  { section: 'unlevered', labels: ['Gross Sale Proceeds'], display: 'Gross Sale Proceeds' },
  { section: 'unlevered', labels: ['Selling & Disposition Costs'], display: 'Selling & Disposition Costs' },
  { section: 'unlevered', labels: ['Unlevered Cash Flow'], display: 'Unlevered Cash Flow', total: true },
  // Debt (levered)
  { section: 'levered', labels: ['Debt Proceeds'], display: 'Debt Proceeds' },
  { section: 'levered', labels: ['Key Money'], display: 'Key Money', optional: true },
  { section: 'levered', labels: ['Interest Expense'], display: 'Interest Expense' },
  { section: 'levered', labels: ['Principal Amortization'], display: 'Principal Amortization' },
  { section: 'levered', labels: ['Refinance / Junior Debt Service'], display: 'Refinance / Junior Debt Service', optional: true },
  { section: 'levered', labels: ['Net Refinance Cash-Out'], display: 'Net refinance cash-out', optional: true },
  { section: 'levered', labels: ['Exit Debt Payoff'], display: 'Exit Debt Payoff' },
  { section: 'levered', labels: ['Net Cash Flow to Equity'], display: 'Net Cash Flow to Equity', total: true },
  // Equity distributions (Partnership allocation, per operating period)
  { section: 'distributions', labels: ['LP Distributions'], display: 'LP Distributions' },
  { section: 'distributions', labels: ['GP Distributions'], display: 'GP Distributions' },
  { section: 'distributions', labels: ['Total Distributions'], display: 'Total Distributions', total: true },
];

/** Map the row specs onto StatementTable rows, reading each worker line by
 *  label. Distribution lines are indexed by operating period (Year 1..N), so
 *  they are shifted one column right of the close column. */
function summaryStatementRows(
  cf: CashFlowStatementOutput,
  n: number,
  distributionsUnavailable: string | null = null,
): StatementRow[] {
  const absentCells = (): StatementCell[] =>
    Array.from({ length: n }, () => ({ text: '—', color: prov.muted }));

  const rows: StatementRow[] = [];
  for (const spec of SUMMARY_ROWS) {
    const lines = cf[spec.section] ?? [];
    let line: CashFlowStatementLine | undefined;
    for (const l of spec.labels) {
      line = lineByLabel(lines, l);
      if (line) break;
    }
    if (!line) {
      if (spec.optional) continue;
      // A distribution row on a deal whose waterfall did not run carries the
      // worker's reason, not "not emitted" — the engine ran and said why.
      const title =
        spec.section === 'distributions' && distributionsUnavailable
          ? isDistributionsWithheld(distributionsUnavailable)
            ? distributionsUnavailable
            : `Awaiting partnership terms — ${distributionsUnavailable}`
          : 'Not emitted by the cash_flow engine for this deal';
      rows.push({
        label: spec.display,
        title,
        state: 'awaiting_data',
        total: spec.total,
        bg: spec.total ? palette.surfaceTint : undefined,
        cells: absentCells(),
      });
      continue;
    }
    const total = line.kind === 'calc' || !!spec.total;
    const values = spec.section === 'distributions' ? [null, ...line.values] : line.values;
    rows.push({
      // Display-only canonical relabel; provenance + lookups key off the
      // worker's own ``line.label``.
      label: STATEMENT_LABEL_CANONICAL[line.label] ?? line.label,
      title: line.note ?? spec.title,
      sub: spec.sub,
      state: rowState(cf, spec.section, line),
      total,
      bg: total ? palette.surfaceTint : undefined,
      cells: statementCells(values, n, { total, linked: line.kind === 'linked' }),
    });
  }

  rows.push({
    label: 'Cumulative levered cash flow (calculated)',
    title: 'Running sum of Net Cash Flow to Equity — the only figure summed in the browser',
    state: 'calculated',
    total: true,
    bg: palette.surfaceTint,
    cells: statementCells(cumulativeLevered(cf, n), n, { total: true, linked: false }),
  });
  return rows;
}

interface SummaryStatementProps {
  cf: CashFlowStatementOutput;
  returns: ReturnsFigures;
  /** Why the distribution rows are empty (B5 ``not_applicable``), else null. */
  distributionsUnavailable: string | null;
  /** Cross-tab navigation (the output-only banner's own `go`). */
  onNavigate: (tab: string, sub?: string) => void;
  /** Returns → Returns Summary, where the FON-118 schedule by exit year is. */
  onViewReturnsByExitYear: () => void;
}

/** The banner-chip link treatment (OutputOnlyBanner), reused inline. */
function LinkChip({ label, onClick, testId }: { label: string; onClick: () => void; testId?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      data-testid={testId}
      className="font-semibold whitespace-nowrap cursor-pointer"
      style={{ color: '#2f4a8c' }}
    >
      {label}
    </button>
  );
}

function SummaryStatement({
  cf,
  returns,
  distributionsUnavailable,
  onNavigate,
  onViewReturnsByExitYear,
}: SummaryStatementProps) {
  const headers = periodHeaders(cf);
  const n = headers.length;
  const linkedSub = (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
      <ProvenanceDot state="linked" size={8} />
      Whole-hold · Returns engine
    </span>
  );
  const irrTiles: { label: string; value: string; present: boolean }[] = [
    { label: 'Levered IRR', value: returns.leveredIrr == null ? '—' : fmtPct(returns.leveredIrr, 1), present: returns.leveredIrr != null },
    { label: 'Unlevered IRR', value: returns.unleveredIrr == null ? '—' : fmtPct(returns.unleveredIrr, 1), present: returns.unleveredIrr != null },
    { label: 'Equity multiple', value: returns.equityMultiple == null ? '—' : `${returns.equityMultiple.toFixed(2)}x`, present: returns.equityMultiple != null },
  ];

  return (
    <SectionCard
      variant="title"
      title="Cash Flow Statement"
      note="Year by year · property → debt → equity → distributions · Close is Year 0"
      data-testid="cash-flow-summary-statement"
    >
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'stretch' }}>
        <div style={{ flex: '1 1 520px', minWidth: 0 }}>
          <StatementTable
            lineItemHeader="LINE ITEM"
            columns={headers}
            gridTemplateColumns={statementGridCols(n)}
            rows={summaryStatementRows(cf, n, distributionsUnavailable)}
            footnote="Every row is a line of the Cash Flow engine's statement, read by label — a line the engine did not publish shows —. Nothing is re-derived here except the cumulative levered cash flow, which is labelled calculated. Distributions are the Partnership allocation of Net Cash Flow to Equity."
          />
          {distributionsUnavailable && (
            <div
              role="status"
              data-testid="cash-flow-distributions-unavailable"
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                gap: 10,
                margin: '10px 14px 4px',
                padding: '10px 14px',
                border: `1px solid ${palette.border}`,
                borderLeft: `3px solid ${prov.amber}`,
                borderRadius: 9,
                background: palette.surfaceTint,
                fontSize: 11.5,
                color: palette.textSecondary,
                lineHeight: 1.5,
              }}
            >
              {isDistributionsWithheld(distributionsUnavailable) ? (
                <span>
                  <span style={{ fontWeight: 600, color: palette.ink }}>LP / GP / Total Distributions are withheld</span>
                  {' — '}
                  {distributionsUnavailable}
                  {'. The waterfall ran, but for one or more years its LP + GP flows do not add up to the levered cash flow it was given, so the rows are not shown rather than shown wrong. The Partnership tab carries the waterfall\'s own figures.'}
                </span>
              ) : (
              <span>
                <span style={{ fontWeight: 600, color: palette.ink }}>LP / GP / Total Distributions are awaiting data</span>
                {' — the partnership waterfall did not run on this deal: '}
                {distributionsUnavailable}
                {'. Enter the GP / LP split, preferred return and promote tiers in Partnership → Waterfall and re-run the model; the rows then read the Partnership allocation of Net Cash Flow to Equity.'}
              </span>
              )}
              {!isDistributionsWithheld(distributionsUnavailable) && (
                <LinkChip
                  label="Partnership → Waterfall →"
                  testId="cash-flow-distributions-partnership-link"
                  onClick={() => onNavigate(PARTNERSHIP_TERMS_LINK.tab, PARTNERSHIP_TERMS_LINK.sub)}
                />
              )}
            </div>
          )}
        </div>
        <div
          data-testid="cash-flow-irr-block"
          style={{
            flex: '0 0 200px',
            display: 'flex',
            flexDirection: 'column',
            gap: 10,
            padding: '14px 14px 14px 12px',
            borderLeft: `1px solid ${palette.hairlineSection}`,
          }}
        >
          {irrTiles.map((t) => (
            <KpiTile
              key={t.label}
              label={t.label}
              value={t.value}
              valueColor={t.present ? prov.green : prov.muted}
              sub={linkedSub}
            />
          ))}
          <div
            data-testid="cash-flow-irr-footnote"
            style={{ fontSize: 11, color: palette.textMuted, lineHeight: 1.5 }}
          >
            IRR is a whole-hold figure, shown once for the hold period — the Returns engine reports one
            levered and one unlevered IRR. IRR by exit year is on Returns → {RETURNS_SUMMARY_LABEL} →{' '}
            {EXIT_SCHEDULE_TITLE}.{' '}
            <LinkChip
              label={`${EXIT_SCHEDULE_TITLE} →`}
              testId="cash-flow-irr-exit-year-link"
              onClick={onViewReturnsByExitYear}
            />
          </div>
          {partnershipIrrTimingNote(returns.waterfallPeriod) && (
            <div
              data-testid="cash-flow-irr-timing-footnote"
              style={{ fontSize: 11, color: palette.textMuted, lineHeight: 1.5 }}
            >
              {partnershipIrrTimingNote(returns.waterfallPeriod)}
            </div>
          )}
        </div>
      </div>
    </SectionCard>
  );
}

// ── Dark-navy statement grid (design/canonical/Cash Flow Tab.dc.html) ───────
// The canonical grid: 230px sticky LINE ITEM column + N right-aligned metric
// cols; #14213d navy header, #c9cede header text, #2a3a5c header dividers, and
// #f7f6f3 row hairlines. Values carry origin by COLOUR — a `calc` (composed
// bottom line) renders bold near-black on the #fbfbf9 subtotal band; a `linked`
// row renders green; a period the row doesn't touch renders a muted em-dash.
// This is exactly the shared `StatementTable`'s `row()`/`dot()` treatment, so
// we map the worker's lines onto it rather than restyling a bespoke table.

/** Design grid template: 230px line-item column + N metric cols (minmax 126px). */
function statementGridCols(n: number): string {
  return `230px repeat(${n},minmax(126px,1fr))`;
}

/** Colour a value cell by the canonical `row()` rule — bold→near-black,
 *  linked→green, calc→grey, absent→muted. Text keeps the signed `cell()`
 *  formatting (parenthesised negatives, em-dash for null). */
function statementCells(
  values: (number | null | undefined)[],
  n: number,
  { total, linked }: { total: boolean; linked: boolean },
): StatementCell[] {
  const bodyColor = total ? prov.black : linked ? prov.green : prov.gray;
  return Array.from({ length: n }, (_, ci) => {
    const v = values[ci];
    return { text: cell(v), color: v == null ? prov.muted : bodyColor };
  });
}

/** Map a worker cash-flow section (unlevered / levered) onto dark-grid rows.
 *  `total` (bold, #fbfbf9 band) tracks the existing `kind === 'calc'` semantics;
 *  the provenance dot keeps the full 6-state `rowState`. */
function sectionRows(
  cf: CashFlowStatementOutput,
  section: 'unlevered' | 'levered',
  n: number,
): StatementRow[] {
  return cf[section].map((line: CashFlowStatementLine) => {
    const total = line.kind === 'calc';
    // FON-44 / FON-82 — the headline NOI row carries its definition in plain
    // sight under the label (and on hover) on the Unlevered statement too.
    const headlineNoi = line.label === NOI_BEFORE_RESERVE_LABEL;
    return {
      // Display-only canonical relabel (NOI basis / FF&E Reserve / CapEx); provenance + footing below
      // still key off the worker's original ``line.label``.
      label: STATEMENT_LABEL_CANONICAL[line.label] ?? line.label,
      title: line.note ?? (headlineNoi ? NOI_BEFORE_RESERVE_DEFINITION : undefined),
      sub: headlineNoi ? NOI_BEFORE_RESERVE_DEFINITION : undefined,
      state: rowState(cf, section, line),
      total,
      bg: total ? palette.surfaceTint : undefined,
      cells: statementCells(line.values, n, { total, linked: line.kind === 'linked' }),
    };
  });
}

/** Summary "Cash Flow Bridge" rows — all composed (calc) lines, so the dot is
 *  Calculated and the emphasised total foots the column. */
function bridgeRows(bridge: CashFlowBridgeRow[], n: number): StatementRow[] {
  return bridge.map((row) => {
    const total = !!row.bold;
    return {
      label: row.label,
      state: 'calculated' as ValueState,
      total,
      bg: total ? palette.surfaceTint : undefined,
      cells: statementCells(row.values, n, { total, linked: false }),
    };
  });
}

function CashFlowStatement({
  cf,
  section,
  title,
  caption,
  footnote,
}: {
  cf: CashFlowStatementOutput;
  section: 'unlevered' | 'levered';
  title: string;
  caption: string;
  footnote?: string;
}) {
  const headers = periodHeaders(cf);
  return (
    <SectionCard variant="title" title={title} note={caption}>
      <StatementTable
        lineItemHeader="LINE ITEM"
        columns={headers}
        gridTemplateColumns={statementGridCols(headers.length)}
        rows={sectionRows(cf, section, headers.length)}
        footnote={footnote}
      />
    </SectionCard>
  );
}
