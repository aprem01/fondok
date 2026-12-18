'use client';

/**
 * IC Memo (FON-54 / FON-72 canonical rebuild) — the decision WORKSPACE.
 *
 * Canonical source: `design/canonical/IC Memo Tab.dc.html`. This is not a
 * read-only export screen: it is the workspace where the analyst records the
 * committee decision — the recommendation (a selectable verdict + confirm),
 * the case for it (an editable thesis, drag-reorderable highlights), the risks
 * against it (drag-reorderable risks), the diligence still open (resolve /
 * accept / review), and the deliverables. Every FIGURE stays anchored to the
 * canonical Base Case model run (read-only, consumed from the engines — FON-73
 * routes the memo context through the canonical run); only the NARRATIVE and
 * the DECISION are editable here.
 *
 * Grounding rules (CLAUDE.md):
 *   • all numbers come from the live engine outputs (`useEngineOutputs` +
 *     `getEngineField`) — never from the prototype's representative placeholders;
 *   • the verdict + thesis + highlights + risks DEFAULT to the deterministic,
 *     numbers-grounded synthesis (`buildRecommendation`) and can be overridden;
 *   • per-figure provenance dots read the real `/provenance` `state`.
 *
 * PERSISTENCE: analyst edits persist through `api.deals.update` into
 * `deal.field_overrides` under the keys `memo_thesis`, `memo_thesis_edited`,
 * `memo_highlights`, `memo_risks`, `memo_recommendation_override`,
 * `memo_recommendation_confirmed` and `memo_diligence`. The worker layers them
 * back through `app/memo_overrides.py` (memo body, live Excel export) — one
 * source of truth. Memo format and section toggles are session-local
 * workspace state (as in the canonical prototype). The IC-ready card reads
 * and writes the DEAL STATUS (Wave 5): it is IC Ready when `deal.status` is,
 * and "Mark as IC Ready" / "Undo IC Ready" go through `api.deals.setStatus`
 * (POST /deals/{id}/status) — the same call as the header status menu.
 *
 * FON-54a (Sam's finding — duplicate machine-named variance flags with
 * implausibly large "NOI impact"):
 *   • diligence items are ONE per business concept (the worker consolidates
 *     `broker_proforma.x_usd` / `broker.x` / `x_usd` into one flag); the title
 *     is business-readable and the raw paths + rule ids live under
 *     "Technical detail";
 *   • "Estimated NOI impact $X" is printed ONLY when the flag's impact basis
 *     is NOI/GOP — a revenue- or expense-line delta says "NOI impact not
 *     estimated", never a dollar figure derived from a revenue delta;
 *   • Resolve / Accept variance status persists (`memo_diligence`, keyed by
 *     concept) so IC readiness reads the same status after a reload and the
 *     Excel export prints it;
 *   • the IC recommendation is a DECISION, not an inference: it reads
 *     "Pending analyst decision" until the analyst selects a verdict AND
 *     confirms it (`memo_recommendation_confirmed`). The Model Assessment card
 *     keeps showing the model's inferred verdict, labelled as such.
 *
 * FON-54 (Sam, 2026-09-14 — "IC Memo stale AI content"): after a Base Case
 * change the model-driven figures updated, Regenerate refreshed the Investment
 * Thesis to the current 32.2% IRR / 3.44x EM, and Key Highlights went on
 * quoting the old -2.5% IRR / 0.88x EM / 0.78x DSCR. One memo, two
 * underwritings.
 *
 * Two causes, both here:
 *   1. `regenThesis` regenerated the THESIS ONLY. Highlights and risks had no
 *      regenerate path at all. There is now ONE action — `applyRegenerate` —
 *      that redrafts thesis + highlights + risks in a single `persist()` patch,
 *      so the three can never be anchored to different runs.
 *   2. Any list interaction (add / edit / delete / reorder / drag) called
 *      `commitList`, which snapshotted the WHOLE generated list — the
 *      `rec.highlights` draft included — into `field_overrides.memo_highlights`.
 *      From then on `effHighlights = highlights ?? rec.highlights` served the
 *      frozen copy for ever, and nothing recorded which run had produced it.
 *
 * So the prose is now STAMPED with the engine run it was drafted against
 * (`memo_thesis_run_id` / `memo_highlights_run_id` / `memo_risks_run_id`) and
 * compared on read against the live run (`runSignature`). A section that
 * cannot be shown to match the current run is FLAGGED — never silently
 * relabelled as fresh — using the shipped FON-75 vocabulary: the `stale_run`
 * ReasonCode and `StaleRunBanner`'s anatomy (warn Card, one-click action, the
 * affected sections listed by name).
 *
 * Analyst prose is never quietly destroyed: `memo_thesis_edited` (and its new
 * siblings `memo_highlights_edited` / `memo_risks_edited`) mark a section as
 * the analyst's, and regenerating one asks first — "Replace my edits" or
 * "Keep my edits". A kept section keeps its OLD stamp and stays flagged,
 * because keeping the analyst's words does not make their figures current.
 */

import { ENTRY_CAP_PROJECTED_SUB, ENTRY_NOI_BASIS, ENTRY_NOI_EARLIER_RUN_NOTE, IN_PLACE_CAP_LABEL, IN_PLACE_CAP_SUB, closedAtEntry, entryCapLabel, inPlaceCap, type EntryBasis } from '@/lib/purchasePrice';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import { History, RefreshCw, Loader2 } from 'lucide-react';
import { Card } from '@/components/ui/Card';
import { fmtCurrency, fmtPct, withArticle } from '@/lib/format';
import { buildDiligenceRows, diligenceSummary, openCriticalCount, type DiligenceRow } from '@/lib/diligenceRows';
import { stabilizedNoiAfterReserve, STABILIZED_NOI_LABEL } from '@/lib/engines/noi';
import { EXIT_SCHEDULE_MISSING, EXIT_SCHEDULE_TITLE, headlineReturns } from '@/lib/engines/returns';
import { ExitScheduleTable } from '@/components/project/ExitScheduleCard';
import { scenarioReturnsIssue, SCENARIO_ISSUE_LABEL, SCENARIO_NEEDS_RERUN } from '@/lib/scenarioGuards';
import { useEngineOutputs, getEngineField } from '@/lib/hooks/useEngineOutputs';
import { asDealYears } from '@/lib/dealYears';
import { useDeal } from '@/lib/hooks/useDeal';
import { useVariance } from '@/lib/hooks/useVariance';
import { useTraceGraph } from '@/lib/hooks/useValueTrace';
import { api, isWorkerConnected, userMessage } from '@/lib/api';
import { setDealStatus } from '@/lib/dealStatus';
import { isProjectStatus } from '@/lib/catalogs';
import type { MarketOverviewResult, ValueState } from '@/lib/api';
import type { Project } from '@/lib/project';
import { ProvenanceDot, palette } from '@/components/design';
import EntryNoiDisclosure from '@/components/project/EntryNoiDisclosure';
import { useToast } from '@/components/ui/Toast';
import { openLineage } from '@/components/project/LineageDrawer';
import { Refused } from '@/components/help/Refused';
import { REASONS, type ReasonCode } from '@/lib/ontology/reasons.generated';

// ── canonical colours (design/canonical/IC Memo Tab.dc.html) ───────────────
const GREEN = 'oklch(45% 0.12 155)';
const AMBER = 'oklch(52% 0.13 65)';
const RED = 'oklch(50% 0.15 30)';
const NAVY = '#14213d';
const LINK = '#2f4a8c';

// ─────────────────────────── metric extraction ───────────────────────────
// Every figure is read from the same live engine outputs the Overview and
// Returns tabs render, so the memo can never disagree with the rest of the app.

export interface DealMetrics {
  propertyName: string;
  location: string | null;
  propertyType: string | null;
  keys: number | null;
  purchasePrice: number | null;
  pricePerKey: number | null;
  noi: number | null;
  capRate: number | null;
  /** FON-122 — what prints instead of the entry cap for a closed-at-purchase hotel without one. */
  capNa: string | null;
  capOnRunRate: boolean;
  /**
   * Fix 2026-11-28 — which figure `entryNoi` is, read from the engine's
   * `expense.run_rate_noi_basis` stamp: the basis is claimed for `held_index`
   * only; an unstamped entry NOI (`earlier_run`) says so and asks for a re-run.
   */
  entryBasis: EntryBasis;
  /**
   * FON-122 (Sam, 2026-11-26) — the entry NOI the entry cap is struck on
   * (`expense.run_rate_noi_at_entry`: Year 1 at today's index, no
   * displacement, before FF&E reserve); null when the run did not publish it.
   */
  entryNoi: number | null;
  /** The in-place cap (T-12): the basis statement's own NOI before reserve ÷ price; null without both. */
  inPlaceCap: number | null;
  t12Ebitda: number | null;
  /** The dated flag when the T-12 is out of date for an entry cap (closed-at-purchase rule); null otherwise. */
  t12OutOfDate: string | null;
  /** Projected Year 1 (`revenue.years[0]`) — displaced where the plan displaces; never "in-place". */
  revpar: number | null;
  adr: number | null;
  occupancy: number | null;
  /**
   * QA round 5 (Sam, 2026-12-07) — the run's T-12 reference occupancy and
   * ADR as published (`revenue.topline_by_year[0].t12_*`): the loader's
   * `_t12_reference`, built from the T-12 P&L revenue actuals (live:
   * 83.21% / $232.77) — NOT the STR report's `ttm_performance` line
   * (82.9% / $233.45), which the Overview and Index Analysis print. Null on a
   * run that carries none. The run publishes no T-12 RevPAR here, so none is
   * derived.
   *
   * FON-130 (Sam, 2026-12-17) — that pair is now only the FALLBACK. The memo
   * quotes the same trailing twelve the Overview prints (the STR report's stated
   * TTM line, else its monthly mean), and `t12Source` names which one it is.
   */
  t12Occupancy: number | null;
  t12Adr: number | null;
  t12Source: InPlaceSource | null;
  /**
   * FON-138 (Sam, 2026-12-17) — the deal's own return targets (Overview →
   * Investment Profile). Null = not set, and then nothing is measured against one.
   */
  targetIrr: number | null;
  targetMoic: number | null;
  leveredIrr: number | null;
  unleveredIrr: number | null;
  equityMultiple: number | null;
  dscr: number | null;
  debtYield: number | null;
  equity: number | null;
  holdYears: number | null;
  renovation: number | null;
  revenueCagr: number | null;
  totalRevenue: number | null;
  totalCost: number | null;
  loanAmount: number | null;
  interestRate: number | null;
  noiMargin: number | null;
  exitValue: number | null;
  hasModel: boolean;
}

function num(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

export type InPlaceSource = 'str_ttm' | 'monthly_average' | 'pnl';

/** The Overview's trailing-twelve pair, as `/market/overview` answered it. */
export interface TrailingTwelve {
  occupancy: number | null;
  adr: number | null;
  basis: 'str_ttm' | 'monthly_average' | null;
}

/**
 * FON-130 — the in-place pair and its source: the STR trailing twelve when it
 * states BOTH figures, else the run's T-12 P&L reference. `undefined` = the STR
 * read has not answered yet: no sentence, rather than one that changes source.
 */
export function inPlacePair(
  trailing: TrailingTwelve | null | undefined,
  pnlOccupancy: number | null,
  pnlAdr: number | null,
): Pick<DealMetrics, 't12Occupancy' | 't12Adr' | 't12Source'> {
  if (trailing === undefined) return { t12Occupancy: null, t12Adr: null, t12Source: null };
  if (trailing?.basis && trailing.occupancy != null && trailing.adr != null) {
    return { t12Occupancy: trailing.occupancy, t12Adr: trailing.adr, t12Source: trailing.basis };
  }
  return {
    t12Occupancy: pnlOccupancy, t12Adr: pnlAdr,
    t12Source: pnlOccupancy != null && pnlAdr != null ? 'pnl' : null,
  };
}

function extractMetrics(
  outputs: ReturnType<typeof useEngineOutputs>['outputs'],
  deal: ReturnType<typeof useDeal>['deal'],
  project: Project,
  trailing: TrailingTwelve | null | undefined,
): DealMetrics {
  const g = <T,>(engine: Parameters<typeof getEngineField>[1], ...path: string[]) =>
    getEngineField<T>(outputs, engine, ...path);

  const revYears = (g<Record<string, unknown>[]>('revenue', 'years') ?? []) as Record<string, unknown>[];
  const expYears = (g<Record<string, unknown>[]>('expense', 'years') ?? []) as Record<string, unknown>[];
  const y1rev = revYears[0] ?? null;
  const y1exp = expYears[0] ?? null;

  const uses = (g<Record<string, unknown>[]>('capital', 'uses') ?? []) as Record<string, unknown>[];
  const purchaseUse = uses.find((u) => /purchase/i.test(String(u?.label ?? '')));
  const renovationUse = uses.find((u) => /renovat/i.test(String(u?.label ?? '')));

  const pricePerKey = num(g<number>('capital', 'price_per_key'));
  const keys = typeof deal?.keys === 'number' && deal.keys > 0 ? deal.keys : null;

  let purchasePrice = num(purchaseUse?.amount);
  if (purchasePrice == null && pricePerKey != null && keys != null) {
    purchasePrice = pricePerKey * keys;
  }

  const noi = y1exp ? num(y1exp.noi_institutional) ?? num(y1exp.noi) : null;
  // FON-122 (Sam, 2026-11-23 / 2026-11-26) — the entry cap is on the entry
  // NOI (Year 1 at today's index, no closure, no displacement)
  // whenever the run published that figure; the in-place (T-12) cap sits beside it.
  const atEntry = closedAtEntry(
    g<number>('revenue', 'closed_months'),
    g<number>('expense', 'run_rate_noi_at_entry'),
    purchasePrice,
    g<string>('expense', 't12_period_end'),
    g<number>('expense', 't12_months_before_close'),
    noi,
    g<string>('expense', 'run_rate_noi_basis'),
  );
  const capNa = atEntry.na ?? null;
  const capOnRunRate = atEntry.normalized;
  const capRate = atEntry.closed
    ? atEntry.cap ?? null
    : atEntry.cap ?? (noi != null && purchasePrice ? noi / purchasePrice : null);
  const t12Ebitda = num(g<number>('expense', 't12_ebitda'));
  const inPlace = inPlaceCap(t12Ebitda, purchasePrice);

  // FON-118 — the returns headline through the ONE reader (sentinel-free; the
  // headline is the selected row of the exit schedule). Nothing derived here.
  const returnsHead = headlineReturns(g<unknown>('returns'));
  const leveredIrr = returnsHead.leveredIrr;
  const equityMultiple = returnsHead.equityMultiple;
  const revpar = y1rev ? num(y1rev.revpar) : null;
  const totalRevenue = y1rev ? num(y1rev.total_revenue) : null;
  // The run's T-12 reference (P&L actuals), when the run published it (topline v2+).
  const toplineY1 = ((g<Record<string, unknown>[]>('revenue', 'topline_by_year') ?? []) as Record<string, unknown>[])[0] ?? null;
  const inPlaceFigures = inPlacePair(
    trailing,
    toplineY1 ? num(toplineY1.t12_occupancy) : null,
    toplineY1 ? num(toplineY1.t12_adr) : null,
  );

  const brand = deal?.brand ?? null;
  const service = deal?.service ?? null;
  const typeParts = [brand, service].filter(Boolean) as string[];
  const propertyType = typeParts.length ? typeParts.join(' · ') : service;

  return {
    propertyName: deal?.name ?? project.name ?? 'Untitled deal',
    location: deal?.city ?? null,
    propertyType,
    keys,
    purchasePrice,
    pricePerKey,
    noi,
    capRate,
    capNa,
    capOnRunRate,
    entryBasis: atEntry.entryBasis,
    entryNoi: atEntry.entryNoi ?? null,
    inPlaceCap: inPlace ?? null,
    t12Ebitda,
    t12OutOfDate: atEntry.outOfDate ?? null,
    revpar,
    adr: y1rev && y1rev.occupancy !== 0 ? num(y1rev.adr) : null,
    occupancy: y1rev ? num(y1rev.occupancy) : null,
    ...inPlaceFigures,
    targetIrr: num(deal?.target_irr),
    targetMoic: num(deal?.target_moic),
    leveredIrr,
    unleveredIrr: returnsHead.unleveredIrr,
    equityMultiple,
    dscr: num(g<number>('debt', 'year_one_dscr')),
    debtYield: num(g<number>('debt', 'year_one_debt_yield')),
    equity: num(g<number>('capital', 'equity_amount')),
    holdYears: returnsHead.holdYears,
    renovation: num(renovationUse?.amount),
    revenueCagr: num(g<number>('revenue', 'total_revenue_cagr')),
    totalRevenue,
    totalCost: num(g<number>('capital', 'total_capital')),
    loanAmount: num(g<number>('capital', 'debt_amount')),
    interestRate: num(g<number>('debt', 'interest_rate')),
    noiMargin: noi != null && totalRevenue ? noi / totalRevenue : null,
    exitValue: returnsHead.grossSalePrice,
    hasModel: leveredIrr != null || equityMultiple != null || revpar != null,
  };
}

// ───────────────────────── recommendation engine ─────────────────────────
// Deterministic institutional-hotel rule set — a defensible, numbers-grounded
// verdict + narrative that the analyst may then override.

type Verdict = 'Proceed' | 'Proceed with Conditions' | 'Do Not Proceed';

/** Review 13 (nit D) / FON-130 — the in-place sentence names its source, the one its figures came from. */
export const IN_PLACE_SOURCE: Record<InPlaceSource, string> = {
  str_ttm: ', per the STR TTM',
  monthly_average: ', per the mean of 12 complete STR rows',
  pnl: ', per the T-12 P&L',
};

/** `neutral` — no verdict: the deal carries no return target to measure against. */
type Tone = 'green' | 'amber' | 'red' | 'neutral';

export interface Recommendation {
  /** Null when no return target is set (or the run has no figure for one). */
  verdict: Verdict | null;
  tone: Tone;
  thesis: string;
  highlights: string[];
  risks: string[];
}

/*
 * FON-138 (Sam, 2026-12-17) — the hurdles are the deal's own: Target LIRR and
 * Target MOIC on the Investment Profile. The memo used to carry its own
 * (15% / 12% IRR, 1.8x / 1.4x, a 1.20x DSCR minimum), which no one had set and no
 * one could find. With no target there is no verdict. There is no DSCR target on
 * the Investment Profile, so DSCR is only held to 1.00x, where cash flow covers
 * debt service: arithmetic, not a hurdle.
 *
 * The two below are NOT hurdles and move no verdict: they decide whether a
 * coverage figure is listed as a strength or as a risk (FON-139).
 */
const DSCR_STRENGTH = 1.3;
const DEBT_YIELD_STRENGTH = 0.1;
const DSCR_BREAK_EVEN = 1.0;

const VERDICT_TONE: Record<Verdict, Tone> = {
  Proceed: 'green', 'Proceed with Conditions': 'amber', 'Do Not Proceed': 'red',
};

const ASSESS_LABEL: Record<Tone, string> = {
  green: 'Clears Hurdles',
  amber: 'Clears with Conditions',
  red: 'Below Hurdles',
  neutral: 'No target set',
};
const TONE_COLOR: Record<Tone, string> = { green: GREEN, amber: AMBER, red: RED, neutral: '#c9cfdd' };

interface TargetCheck {
  /** "Levered IRR of 6.6%" opens a sentence; `noun` sits inside one. */
  name: 'Levered IRR' | 'Equity multiple';
  noun: 'levered IRR' | 'equity multiple';
  actual: string;
  target: string;
  met: boolean;
}

/**
 * The two figures of one target check, printed. When they round to the same
 * words without being equal ("15.0% is below the 15.0% target"), both take more
 * decimals until they differ.
 */
function printedPair(actual: number, target: number, print: (v: number, d: number) => string, digits: number): [string, string] {
  for (let d = digits; d < digits + 3; d += 1) {
    if (print(actual, d) !== print(target, d) || actual === target) return [print(actual, d), print(target, d)];
  }
  return [print(actual, digits), print(target, digits)];
}

const printPct = (v: number, d: number): string => fmtPct(v, d);
const printMultiple = (v: number, d: number): string => `${v.toFixed(d)}x`;

/** Every target the deal sets that the run has a figure for. A figure that differs from its target only beyond the decimals above meets it. */
export function targetChecks(m: Pick<DealMetrics, 'leveredIrr' | 'equityMultiple' | 'targetIrr' | 'targetMoic'>): TargetCheck[] {
  const out: TargetCheck[] = [];
  const add = (name: TargetCheck['name'], noun: TargetCheck['noun'], actual: number | null, target: number | null, print: (v: number, d: number) => string, digits: number) => {
    if (actual == null || target == null) return;
    const [a, t] = printedPair(actual, target, print, digits);
    out.push({ name, noun, actual: a, target: t, met: actual >= target || a === t });
  };
  add('Levered IRR', 'levered IRR', m.leveredIrr, m.targetIrr, printPct, 1);
  add('Equity multiple', 'equity multiple', m.equityMultiple, m.targetMoic, printMultiple, 2);
  return out;
}

/** "its targets of a 15.0% levered IRR and a 1.80x equity multiple" */
const targetPhrase = (checks: TargetCheck[]): string =>
  `its target${checks.length > 1 ? 's' : ''} of ${checks.map((c) => withArticle(`${c.target} ${c.noun}`)).join(' and ')}`;

/** The Model Assessment card's figures line: each return beside its target when one is set, then DSCR as a figure. */
export function assessmentLine(m: DealMetrics): string {
  const checks = targetChecks(m);
  const vs = (name: TargetCheck['name'], fallback: string): string => {
    const c = checks.find((x) => x.name === name);
    return c ? `${name} ${c.actual} vs. ${c.target} target` : `${name} ${fallback}`;
  };
  return [
    vs('Levered IRR', pctOr(m.leveredIrr)),
    vs('Equity multiple', xMult(m.equityMultiple)),
    `DSCR ${xMult(m.dscr)}`,
  ].join(' · ');
}

export function buildRecommendation(m: DealMetrics): Recommendation | null {
  if (!m.hasModel) return null;

  const irr = m.leveredIrr;
  const mult = m.equityMultiple;
  const dscr = m.dscr;

  const checks = targetChecks(m);
  const missed = checks.filter((c) => !c.met);
  const metTargets = checks.filter((c) => c.met);
  const targetsSet = (m.targetIrr != null ? 1 : 0) + (m.targetMoic != null ? 1 : 0);
  // Printed against 1.00x by the same rule: 0.996x never reads "1.00x does not cover".
  const [coverage, breakEven] = dscr != null ? printedPair(dscr, DSCR_BREAK_EVEN, printMultiple, 2) : ['', ''];
  // The debt engine publishes no DSCR when Year-1 NOI is zero or negative: nothing
  // covers the debt service then, which is worse than a low ratio, never better.
  const noIncome = dscr == null && m.debtYield != null && m.debtYield <= 0 && m.loanAmount != null && m.loanAmount > 0;
  const uncovered = noIncome || (dscr != null && dscr < DSCR_BREAK_EVEN && coverage !== breakEven);
  // Strength or risk is decided on the figures as printed, so "1.30x is tight" never prints beside a 1.30x line.
  const [dscrText, dscrLine] = dscr != null ? printedPair(dscr, DSCR_STRENGTH, printMultiple, 2) : ['', ''];
  const dscrStrong = dscr != null && (dscr >= DSCR_STRENGTH || dscrText === dscrLine);
  const [dyText, dyLine] = m.debtYield != null ? printedPair(m.debtYield, DEBT_YIELD_STRENGTH, printPct, 1) : ['', ''];
  const dyStrong = m.debtYield != null && (m.debtYield >= DEBT_YIELD_STRENGTH || dyText === dyLine);
  // Under 1.00x the equity does not come back: never a strength, whatever the target.
  const [multText, multOne] = mult != null ? printedPair(mult, 1, printMultiple, 2) : ['', ''];
  const losesEquity = mult != null && mult < 1 && multText !== multOne;

  let verdict: Verdict | null;
  if (!checks.length) verdict = null;
  else if (!metTargets.length) verdict = 'Do Not Proceed';
  else if (missed.length || checks.length < targetsSet || uncovered) verdict = 'Proceed with Conditions';
  else verdict = 'Proceed';
  const tone: Tone = verdict ? VERDICT_TONE[verdict] : 'neutral';

  // Review pass 4 (F26): the hold is a deal fact from the returns engine. When
  // it published none, the clause is omitted — never a default year.
  const holdPhrase = m.holdYears != null ? ` over ${withArticle(`${m.holdYears}-year hold`)}` : '';
  const basis = m.pricePerKey != null ? `${fmtCurrency(m.pricePerKey, { compact: true })}/key` : null;

  // Sam's QA (2026-11-26): "a 8.3%" — every number-led phrase takes the article
  // it is read with (`withArticle`: "an 8.3%", "an 11%", "a 7%").
  const thesisBits: string[] = [];
  if (m.purchasePrice != null) {
    const amount = fmtCurrency(m.purchasePrice, { compact: true });
    thesisBits.push(`At ${withArticle(amount)} basis${basis ? ` (${basis})` : ''}`);
  }
  // The return as its target check printed it, so a near miss reads 14.96% in both sentences.
  const printed = (name: TargetCheck['name'], plain: string): string => checks.find((c) => c.name === name)?.actual ?? plain;
  const irrText = printed('Levered IRR', pctOr(irr));
  // A met target under 1.00x takes the risk sentence's print: one figure, one spelling.
  const missedMult = missed.some((c) => c.name === 'Equity multiple');
  const multPrinted = losesEquity && !missedMult ? multText : printed('Equity multiple', xMult(mult));
  if (irr != null && mult != null) {
    thesisBits.push(
      `the deal underwrites to ${withArticle(irrText)} levered IRR and ${withArticle(multPrinted)} equity multiple${holdPhrase}`,
    );
  } else if (irr != null) {
    thesisBits.push(`the deal underwrites to ${withArticle(irrText)} levered IRR${holdPhrase}`);
  }
  if (m.capRate != null) {
    // FON-122 — the cap names the entry NOI it is struck on; when that is not
    // the projected Year 1 (a closure, displacement or ramp was taken out) it
    // says so and prints both figures, so "8.3% beside $1.65M" reads as intended.
    const cap = `entering on ${withArticle(fmtPct(m.capRate, 1))} entry cap`;
    if (m.capOnRunRate && m.entryNoi != null) {
      thesisBits.push(
        `${cap} against ${fmtCurrency(m.entryNoi, { compact: true })} of entry NOI (${ENTRY_NOI_BASIS})${
          m.noi != null ? `, not the ${fmtCurrency(m.noi, { compact: true })} projected Year-1 NOI` : ''
        }`,
      );
    } else if (m.entryBasis === 'earlier_run' && m.entryNoi != null) {
      // Fix 2026-11-28 — an entry NOI the run published WITHOUT the engine's
      // basis stamp: the thesis says what it is and never the basis.
      thesisBits.push(`${cap} against ${fmtCurrency(m.entryNoi, { compact: true })} of entry NOI (${ENTRY_NOI_EARLIER_RUN_NOTE})`);
    } else if (m.entryNoi != null || m.noi != null) {
      // `!= null`, not truthiness: an entry NOI of exactly $0 still prints "$0".
      thesisBits.push(`${cap} against ${fmtCurrency((m.entryNoi ?? m.noi) as number, { compact: true })} of Year-1 NOI`);
    } else {
      thesisBits.push(cap);
    }
  }
  // Review pass 4 (F27): whichever bit opens the sentence is capitalised — with
  // no purchase price the first is "the deal underwrites to…".
  if (thesisBits.length) thesisBits[0] = thesisBits[0].charAt(0).toUpperCase() + thesisBits[0].slice(1);
  let thesis = thesisBits.length ? `${thesisBits.join(', ')}. ` : '';
  if (verdict == null) {
    thesis += targetsSet
      ? 'The run published no return to measure against the target on the Investment Profile, so the model gives no verdict.'
      : 'No return target is set on the Investment Profile, so the model gives the figures without a verdict.';
  } else if (verdict === 'Proceed') {
    thesis += `The deal meets ${targetPhrase(checks)}.`;
  } else if (verdict === 'Do Not Proceed') {
    thesis += `The deal misses ${targetPhrase(checks)}; it should be repriced or restructured before it can be advanced.`;
  } else {
    const open: string[] = [];
    if (missed.length) open.push(`misses ${targetPhrase(missed)}`);
    if (checks.length < targetsSet) open.push('has no figure for its other target');
    if (uncovered) open.push(`does not cover Year-1 debt service${coverage ? ` (${coverage})` : ''}`);
    thesis += `The deal meets ${targetPhrase(metTargets)} but ${open.join(' and ')}; that should be resolved before committing.`;
  }

  // FON-139 (Sam, 2026-12-17) — highlights are the case FOR the deal: a target
  // met, coverage in hand, the basis and the hotel's positioning. A shortfall is a
  // risk and is said there only; no point sits in both lists.
  const highlights: string[] = [];
  for (const c of metTargets) {
    if (c.name === 'Equity multiple' && losesEquity) continue;
    highlights.push(`${c.name} of ${c.actual} meets the ${c.target} target${c.name === 'Levered IRR' ? holdPhrase : ''}.`);
  }
  if (basis) highlights.push(`Entry basis of ${basis}${m.purchasePrice != null ? ` (${fmtCurrency(m.purchasePrice, { compact: true })} total)` : ''}.`);
  if (dscr != null && dscrStrong) {
    highlights.push(`Year-1 DSCR of ${dscrText} covers debt service with ${withArticle(fmtPct(dscr - 1, 0))} cushion.`);
  }
  // QA round 5 (Sam, 2026-12-07) — these are the PROJECTED Year-1 figures
  // (displaced where the plan displaces), so the sentence says "Year 1";
  // the hotel's own trading is the separate T-12 sentence, printed only when
  // the run published it. Nothing here is derived.
  // The occupancy clause is dropped when the risk list says it leaves no upside.
  const fullHouse = m.occupancy != null && m.occupancy >= 0.8;
  if (m.revpar != null) {
    highlights.push(
      `Year 1 RevPAR of ${fmtCurrency(m.revpar)}${m.occupancy != null && !fullHouse ? ` at ${fmtPct(m.occupancy, 0)} occupancy` : ''}${m.adr != null ? ` (${fmtCurrency(m.adr)} ADR)` : ''}.`,
    );
  }
  if (m.t12Occupancy != null && m.t12Adr != null) {
    // Review 13 (nit D): name the source, as the Overview row and the deck name theirs.
    highlights.push(`In-place (T-12) occupancy of ${fmtPct(m.t12Occupancy, 0)} at ${fmtCurrency(m.t12Adr)} ADR${m.t12Source ? IN_PLACE_SOURCE[m.t12Source] : ''}.`);
  }
  if (dyStrong) {
    highlights.push(`Year-1 debt yield of ${dyText} on the loan.`);
  }

  const risks: string[] = [];
  for (const c of missed) risks.push(`${c.name} of ${c.actual} is below the ${c.target} target.`);
  if (losesEquity && !missedMult) {
    risks.push(`Equity multiple of ${multText} returns less than the equity invested.`);
  }
  if (noIncome) {
    risks.push('Year-1 NOI after the FF&E reserve is zero or negative, so it covers none of the debt service; a reserve or more equity has to carry the gap.');
  } else if (uncovered) {
    risks.push(`Year-1 DSCR of ${coverage} does not cover debt service; a reserve or more equity has to carry the gap.`);
  } else if (dscr != null && !dscrStrong) {
    risks.push(`Year-1 DSCR of ${dscrText} is tight; a NOI shortfall would pressure debt service.`);
  }
  if (m.debtYield != null && !dyStrong && !noIncome) risks.push(`Debt yield of ${dyText} is thin — refinance risk if rates stay elevated at exit.`);
  if (m.renovation != null && m.renovation > 0) {
    risks.push(
      `Business plan requires ${fmtCurrency(m.renovation, { compact: true })} of renovation — execution, timing, and displacement risk to the ramp.`,
    );
  }
  if (fullHouse) {
    risks.push(`Year 1 occupancy of ${fmtPct(m.occupancy as number, 0)} leaves limited occupancy upside; RevPAR growth must come from ADR.`);
  }
  if (m.revenueCagr != null && m.revenueCagr > 0) {
    risks.push(`Pro forma assumes ${withArticle(fmtPct(m.revenueCagr, 1))} revenue CAGR — a softer demand environment compresses returns.`);
  }
  if (risks.length < 3) risks.push('Exit value depends on cap-rate assumptions at sale; cap-rate expansion would compress the equity multiple.');
  if (risks.length < 3) risks.push('Returns are levered to RevPAR performance; a demand or new-supply shock pressures the pro forma.');

  return { verdict, tone, thesis, highlights, risks: risks.slice(0, 6) };
}

// ─────────────────────────── formatting helpers ───────────────────────────
const mm = (v: number | null): string => (v == null ? '—' : `${v < 0 ? '−$' : '$'}${(Math.abs(v) / 1e6).toFixed(2)}M`);
const perKeyK = (v: number | null): string => (v == null ? '—' : `$${Math.round(v / 1000)}K`);
const whole$ = (v: number | null): string => (v == null ? '—' : `$${Math.round(v)}`);
const xMult = (v: number | null): string => (v == null ? '—' : `${v.toFixed(2)}x`);
const pctOr = (v: number | null, d = 1): string => (v == null ? '—' : fmtPct(v, d));

/**
 * The lines under the entry cap tile (review 2026-11-27). A REFUSED cap
 * (closed hotel: stale T-12 / not yet open) is checked first and points at
 * yield on cost — `closedAtEntry` keeps `entryNoi` when the T-12 is out of
 * date, and the tile used to print "n/a, T-12 ends …" over "Entry NOI $X ·
 * <basis>" (a refused cap shows no basis). Then the entry NOI and its basis
 * when the run published that NOI (`!= null`: an entry NOI of $0 is still
 * one); a cap on the projected Year 1 says so.
 */
function entryCapSub(m: DealMetrics): string[] {
  // Rule (d), 2026-11-28: the figure prints whenever it exists, refused cap or not; yield on cost alone only without one.
  if (m.capNa != null) return m.entryNoi != null ? [`Entry NOI ${mm(m.entryNoi)}`, 'See Yield on Cost on Returns'] : ['See Yield on Cost on Returns'];
  // Fix 2026-11-28 — the basis is said of a STAMPED entry NOI only; an earlier run's names itself.
  if (m.entryNoi != null) return [`Entry NOI ${mm(m.entryNoi)}`, m.entryBasis === 'held_index' ? ENTRY_NOI_BASIS : ENTRY_NOI_EARLIER_RUN_NOTE];
  if (m.capRate != null) return [ENTRY_CAP_PROJECTED_SUB];
  return [];
}

/** The Capitalization row's value for the same cap: the refusal alone ("n/a, …"), "8.32% · Entry NOI $3.03M", or the cap alone when the run published no entry NOI. */
function entryCapRow(m: DealMetrics): string {
  if (m.capNa != null) return m.capNa;
  const cap = pctOr(m.capRate, 2);
  if (m.entryNoi != null) return `${cap} · Entry NOI ${mm(m.entryNoi)}`;
  if (m.capRate != null) return `${cap} · projected Year 1 NOI`;
  return cap;
}

// ─────────────────────────── memo point model ─────────────────────────────
interface MemoPoint {
  t: string;
  ai: boolean;
}
type ListKey = 'highlights' | 'risks';

function asPoints(v: unknown): MemoPoint[] | null {
  if (!Array.isArray(v)) return null;
  const out: MemoPoint[] = [];
  for (const it of v) {
    if (it && typeof it === 'object' && typeof (it as MemoPoint).t === 'string') {
      out.push({ t: (it as MemoPoint).t, ai: !!(it as MemoPoint).ai });
    }
  }
  return out;
}

// ──────────────────── AI-drafted narrative freshness (FON-54) ─────────────
// The memo's three AI-drafted sections. They are regenerated as ONE SET and
// each carries the engine run it was drafted against, so the memo can never
// hold two underwritings at once without saying so.

type AiSectionKey = 'thesis' | 'highlights' | 'risks';

const AI_SECTION_ORDER: readonly AiSectionKey[] = ['thesis', 'highlights', 'risks'];

const AI_SECTION_LABEL: Record<AiSectionKey, string> = {
  thesis: 'Investment Thesis',
  highlights: 'Key highlights',
  risks: 'Key risks & considerations',
};

/** `field_overrides` key holding each section's prose. */
const AI_CONTENT_KEY: Record<AiSectionKey, string> = {
  thesis: 'memo_thesis',
  highlights: 'memo_highlights',
  risks: 'memo_risks',
};

/** `field_overrides` key marking the section as the ANALYST's writing. */
const AI_EDITED_KEY: Record<AiSectionKey, string> = {
  thesis: 'memo_thesis_edited',
  highlights: 'memo_highlights_edited',
  risks: 'memo_risks_edited',
};

/** `field_overrides` key stamping the run the section was drafted against. */
const AI_RUN_KEY: Record<AiSectionKey, string> = {
  thesis: 'memo_thesis_run_id',
  highlights: 'memo_highlights_run_id',
  risks: 'memo_risks_run_id',
};

/**
 * The engine run the figures on screen came from — the stamp a drafted
 * section carries so a later read can PROVE the prose and the numbers describe
 * the same underwriting rather than assume it.
 *
 * FON-73 serves one canonical run, so in the normal case this is that run's
 * id. A deal that has never completed a full chain falls back to the worker's
 * legacy per-engine latest, where rows can carry different ids; the signature
 * is then the sorted set of them. Either way it is READ from what the worker
 * published (`engine_runner` owns minting run ids) — nothing is invented here.
 */
function runSignature(
  outputs: { engines?: Record<string, { run_id?: string | null } | null> } | null,
): string | null {
  const ids = new Set<string>();
  for (const row of Object.values(outputs?.engines ?? {})) {
    const id = row?.run_id;
    if (typeof id === 'string' && id.trim()) ids.add(id.trim());
  }
  return ids.size ? [...ids].sort().join('|') : null;
}

/**
 * How current one AI-drafted section is.
 *
 *   `derived`  nothing is pinned — the section renders live from this run's
 *              outputs, so it cannot disagree with them.
 *   `current`  pinned prose whose stamp IS this run, its targets and the rules.
 *   `stale`    pinned prose stamped with a DIFFERENT one — Sam's defect.
 *   `unknown`  pinned prose with no stamp (written before this shipped), or a
 *              run that cannot be named. Not provably stale, and not provably
 *              current either — so it is disclosed, never assumed fresh.
 */
type Freshness = 'derived' | 'current' | 'stale' | 'unknown';

function freshnessOf(pinned: boolean, stamp: string | null, runSig: string | null): Freshness {
  if (!pinned) return 'derived';
  if (!stamp || !runSig) return 'unknown';
  return stamp === runSig ? 'current' : 'stale';
}

/**
 * FON-138 — the rule set a draft was written by, carried in its stamp with the
 * return targets it was measured on. Bump it when the drafted wording's MEANING
 * changes: pinned drafts from the earlier rules are then flagged, not served.
 */
const DRAFT_RULES = '|rules:2';

/** A section whose currency cannot be demonstrated must be shown as such. */
const isFlagged = (f: Freshness): boolean => f === 'stale' || f === 'unknown';

/** The chip each flagged state wears — neither claims more than it knows. */
const FRESHNESS_CHIP: Record<'stale' | 'unknown', string> = {
  stale: 'Earlier draft',
  unknown: 'Run not recorded',
};

/** How each flagged state is spelled out in the banner's section list. */
const FRESHNESS_NOTE: Record<'stale' | 'unknown', string> = {
  stale: 'drafted against an earlier model run, return target or drafting rule',
  unknown: 'the run it was drafted against was never recorded',
};

/** A persisted run stamp, or null — blank/non-string reads as unstamped. */
function asStamp(v: unknown): string | null {
  return typeof v === 'string' && v.trim() ? v.trim() : null;
}

// ─────────────────────────── decision + diligence model ───────────────────
// Canonical wording while no verdict has been selected AND confirmed. Must
// match the worker's `app/memo_overrides.py::PENDING_DECISION` — the memo body
// and the live Excel export print the same string.
const PENDING_DECISION = 'Pending analyst decision';

type DilStatus = 'Open' | 'Resolved' | 'Accepted';
/** Persisted shape (`field_overrides.memo_diligence[concept]`) + UI-only `details`. */
interface DilState {
  status: DilStatus;
  note?: string;
  updated_at?: string;
  details: boolean;
}
const DIL_STATUSES: readonly DilStatus[] = ['Open', 'Resolved', 'Accepted'];

/** Hydrate the persisted `memo_diligence` map; unknown statuses read as Open. */
function asDiligence(v: unknown): Record<string, DilState> | null {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return null;
  const out: Record<string, DilState> = {};
  for (const [concept, entry] of Object.entries(v as Record<string, unknown>)) {
    if (!concept.trim()) continue;
    const e = (entry && typeof entry === 'object' ? entry : { status: entry }) as Record<string, unknown>;
    const status = e.status;
    if (typeof status !== 'string' || !(DIL_STATUSES as readonly string[]).includes(status)) continue;
    out[concept] = {
      status: status as DilStatus,
      note: typeof e.note === 'string' && e.note.trim() ? e.note : undefined,
      updated_at: typeof e.updated_at === 'string' ? e.updated_at : undefined,
      details: false,
    };
  }
  return out;
}

/** Strip UI-only state before persisting — status (+ note / timestamp) only. */
function serializeDiligence(d: Record<string, DilState>): Record<string, { status: DilStatus; note?: string; updated_at?: string }> {
  const out: Record<string, { status: DilStatus; note?: string; updated_at?: string }> = {};
  for (const [concept, s] of Object.entries(d)) {
    out[concept] = { status: s.status, ...(s.note ? { note: s.note } : {}), ...(s.updated_at ? { updated_at: s.updated_at } : {}) };
  }
  return out;
}

// ─────────────────────────── section toggles ──────────────────────────────
interface Sections {
  deal: boolean;
  thesis: boolean;
  hr: boolean;
  uw: boolean;
  scen: boolean;
  dil: boolean;
}
type MemoFormat = 'Condensed' | 'Standard' | 'Expanded';

// ══════════════════ narrative-freshness surfaces (FON-54) ═════════════════

/**
 * The memo's narrative cannot be shown to describe the run its figures came
 * from.
 *
 * Deliberately the FON-75 `StaleRunBanner` anatomy — warn Card, `History`
 * glyph, the `stale_run` ontology explanation, the affected sections listed
 * by name, one action that fixes it — because it is the same fact about a
 * different artifact: there an old RUN read against a newer model, here older
 * PROSE read against a newer run. Same vocabulary, not a second mechanism.
 *
 * Renders nothing when every section is provably current, which is the
 * ordinary case.
 */
function MemoNarrativeStaleBanner({
  sections,
  freshness,
  regenerating,
  onRegenerate,
  analystOwned,
  onChecked,
}: {
  sections: readonly AiSectionKey[];
  freshness: Record<AiSectionKey, Freshness>;
  regenerating: boolean;
  onRegenerate: () => void;
  /** Sections in the analyst's own words: only these can be marked as checked. */
  analystOwned: readonly AiSectionKey[];
  onChecked: (k: AiSectionKey) => void;
}) {
  if (sections.length === 0) return null;
  const many = sections.length > 1;
  return (
    <Card
      className="p-4 mb-4 border-warn-500/40 bg-warn-50"
      role="status"
      data-testid="memo-narrative-stale"
    >
      <div className="flex items-start gap-3">
        <History size={18} className="text-warn-700 flex-shrink-0 mt-0.5" aria-hidden="true" />
        <div className="flex-1 min-w-0">
          <div className="text-[13.5px] font-semibold text-warn-700">
            {many
              ? `${sections.length} narrative sections cannot be shown to match the current model run and targets`
              : `${AI_SECTION_LABEL[sections[0]]} cannot be shown to match the current model run and targets`}
          </div>
          <p className="text-[12px] text-warn-700/80 mt-0.5">{REASONS.stale_run.explanation}</p>
          <p className="text-[12px] text-warn-700/80 mt-1.5">
            Every figure below comes from the current Base Case run.{' '}
            {many ? 'These sections were written' : 'This section was written'} earlier and can still
            quote the underwriting as it stood then — an IC memo must never show two different numbers
            for the same deal. Regenerating redrafts the Investment Thesis, Key highlights and Key risks
            together, from this run.
          </p>
          <ul className="mt-2 space-y-1" data-testid="memo-narrative-stale-sections">
            {sections.map((k) => (
              <li key={k} className="text-[12px] font-semibold text-warn-700">
                {AI_SECTION_LABEL[k]} — {FRESHNESS_NOTE[freshness[k] as 'stale' | 'unknown']}
                {analystOwned.includes(k) && (
                  <button
                    type="button"
                    disabled={regenerating}
                    onClick={() => onChecked(k)}
                    data-testid={`memo-checked-${k}`}
                    className="ml-2 underline font-medium disabled:opacity-60"
                  >
                    I checked my text against this run
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
        <button
          type="button"
          onClick={onRegenerate}
          disabled={regenerating}
          className="inline-flex items-center gap-1.5 rounded-md bg-warn-700 px-3 py-1.5 text-[12px] font-medium text-white hover:bg-warn-600 disabled:opacity-60 flex-shrink-0"
        >
          {regenerating ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
          {regenerating ? 'Regenerating…' : 'Regenerate all'}
        </button>
      </div>
    </Card>
  );
}

/**
 * Regenerating would overwrite prose the analyst wrote themselves, so it asks
 * first. There is no third path where the words vanish quietly.
 *
 * "Keep my edits" is not a free pass: the kept section keeps its original run
 * stamp and goes on being flagged, because keeping someone's wording does not
 * certify the figures inside it.
 */
function RegenerateConfirm({
  sections,
  busy,
  onReplace,
  onKeep,
  onCancel,
}: {
  sections: readonly AiSectionKey[];
  busy: boolean;
  onReplace: () => void;
  onKeep: () => void;
  onCancel: () => void;
}) {
  const names = sections.map((k) => AI_SECTION_LABEL[k]);
  const list =
    names.length === 1
      ? names[0]
      : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  const many = names.length > 1;
  return (
    <Card
      className="p-4 mb-4 border-brand-500/40 bg-surface"
      role="alertdialog"
      aria-label="Regenerate the memo narrative"
      data-testid="memo-regen-confirm"
    >
      <div className="text-[13.5px] font-semibold text-ink-900">
        {list} {many ? 'are' : 'is'} your own writing
      </div>
      <p className="text-[12px] text-ink-500 mt-1">
        Regenerating redrafts the Investment Thesis, Key highlights and Key risks together from the
        current model run, so the memo carries one underwriting. {list} {many ? 'were' : 'was'} edited
        by hand — a redraft replaces {many ? 'those words' : 'that wording'}.
      </p>
      <div className="flex items-center gap-3 mt-3 flex-wrap">
        <button
          type="button"
          disabled={busy}
          onClick={onReplace}
          data-testid="memo-regen-replace"
          className="inline-flex items-center gap-1.5 rounded-md bg-ink-900 px-3 py-1.5 text-[12px] font-medium text-white disabled:opacity-60"
        >
          Replace my edits
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onKeep}
          data-testid="memo-regen-keep"
          className="inline-flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-[12px] font-medium text-ink-900 disabled:opacity-60"
        >
          Keep my edits
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onCancel}
          data-testid="memo-regen-cancel"
          className="text-[12px] font-medium text-ink-500 disabled:opacity-60"
        >
          Cancel
        </button>
      </div>
      <p className="text-[11.5px] text-ink-500 mt-2">
        Keeping {many ? 'them' : 'it'} leaves {many ? 'those sections' : 'that section'} flagged as not
        matching this run — your wording is preserved, its figures are not certified.
      </p>
    </Card>
  );
}

// ═══════════════════════════════ view ═════════════════════════════════════


export default function ICMemoTab({ project }: { project: Project }) {
  const params = useParams();
  const routeId = typeof params?.id === 'string' ? params.id : null;
  const dealId = routeId ?? String(project.id);
  const isMock = /^\d+$/.test(dealId);
  const liveMode = isWorkerConnected() && !isMock;

  const { outputs } = useEngineOutputs(dealId);
  const { deal, error: dealError, refresh } = useDeal(dealId);
  const variance = useVariance(dealId);

  // FON-130 — the Overview's own trailing twelve. `undefined` until it answers;
  // a failed read, or a deal with no STR source, falls back to the T-12 P&L pair.
  const [trailing, setTrailing] = useState<TrailingTwelve | null | undefined>(liveMode ? undefined : null);
  useEffect(() => {
    if (!liveMode) { setTrailing(null); return; }
    setTrailing(undefined);
    const ac = new AbortController();
    api.market.overview(dealId, ac.signal)
      .then((d) => {
        const o = (d ?? {}) as MarketOverviewResult;
        setTrailing({ occupancy: num(o.trailing_12_occupancy), adr: num(o.trailing_12_adr), basis: o.trailing_12_basis ?? null });
      })
      .catch(() => { if (!ac.signal.aborted) setTrailing(null); });
    return () => ac.abort();
  }, [dealId, liveMode]);

  const metrics = useMemo(() => extractMetrics(outputs, deal, project, trailing), [outputs, deal, project, trailing]);
  // FON-118 — the compact returns-by-exit-year table under the Returns group.
  // Same rows the Returns section prints; the headline above is unchanged.
  const returnsHead = useMemo(() => headlineReturns(getEngineField<unknown>(outputs, 'returns')), [outputs]);
  const projectionDealYears = asDealYears(getEngineField<unknown>(outputs, 'revenue', 'projection_deal_years'));
  const rec = useMemo(() => buildRecommendation(metrics), [metrics]);
  // Until the deal row is read its targets and saved memo are unknown, not absent.
  const dealUnread = liveMode && deal == null;
  const inPlaceUnread = liveMode && trailing === undefined;

  // ── Export deliverables (FON-54; PDF/PPTX re-gated FON-54b) — render the LIVE deal via the worker's
  // authenticated export routes, stream the file back and trigger a browser
  // save. Gated on a completed model run + live deal (never for demo/mock ids).
  const { toast } = useToast();
  const [exportBusy, setExportBusy] = useState<null | 'excel' | 'memo.pdf' | 'presentation.pptx'>(null);
  const hasRun = outputs != null && Object.keys(outputs.engines ?? {}).length > 0;
  const canExport = liveMode && hasRun;
  const EXPORT_LABELS: Record<'excel' | 'memo.pdf' | 'presentation.pptx', string> = {
    excel: 'Excel model',
    'memo.pdf': 'IC memo',
    'presentation.pptx': 'deal presentation',
  };
  const exportFilename = (ext: string): string => {
    const base = metrics.propertyName || project.name || 'deal';
    const slug =
      base.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60) ||
      'deal';
    return `fondok-${slug}${ext}`;
  };
  const handleExport = async (
    path: 'excel' | 'memo.pdf' | 'presentation.pptx',
    ext: string,
  ): Promise<void> => {
    if (!canExport || exportBusy) return;
    setExportBusy(path);
    toast(`Generating ${EXPORT_LABELS[path]}…`, { type: 'info' });
    try {
      await api.exports.download(dealId, path, exportFilename(ext));
      toast(`${EXPORT_LABELS[path]} downloaded`, { type: 'success' });
    } catch (err) {
      toast(
        `Couldn't generate ${EXPORT_LABELS[path]}: ${err instanceof Error ? err.message : 'Unknown error'}`,
        { type: 'error' },
      );
    } finally {
      setExportBusy(null);
    }
  };

  // Computed-value provenance — per-figure dots read the real /provenance state.
  const capitalTrace = useTraceGraph('capital');
  const returnsTrace = useTraceGraph('returns');
  const debtTrace = useTraceGraph('debt');
  const expenseTrace = useTraceGraph('expense');
  const revenueTrace = useTraceGraph('revenue');
  const provState = useCallback(
    (engine: string, path: string, fallback: ValueState): ValueState => {
      const g =
        engine === 'capital' ? capitalTrace
          : engine === 'returns' ? returnsTrace
            : engine === 'debt' ? debtTrace
              : engine === 'expense' ? expenseTrace
                : revenueTrace;
      return g.get(path)?.state ?? fallback;
    },
    [capitalTrace, returnsTrace, debtTrace, expenseTrace, revenueTrace],
  );

  // ── editable / persisted workspace state ───────────────────────────────
  const [verdictOverride, setVerdictOverride] = useState<Verdict | null>(null);
  const [verdictConfirmed, setVerdictConfirmed] = useState(false);
  const [recMenuOpen, setRecMenuOpen] = useState(false);
  const [thesisText, setThesisText] = useState<string | null>(null);
  const [thesisEdited, setThesisEdited] = useState(false);
  const [thesisEditing, setThesisEditing] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const [highlights, setHighlights] = useState<MemoPoint[] | null>(null);
  const [risks, setRisks] = useState<MemoPoint[] | null>(null);
  // FON-54 — analyst authorship of the two curated lists, the twin of
  // `memo_thesis_edited`. A list the analyst has touched is the analyst's.
  const [highlightsEdited, setHighlightsEdited] = useState(false);
  const [risksEdited, setRisksEdited] = useState(false);
  // FON-54 — the engine run each drafted section was written against.
  const [stamps, setStamps] = useState<Record<AiSectionKey, string | null>>({
    thesis: null, highlights: null, risks: null,
  });
  // Open while a regenerate is waiting on the analyst's answer about their
  // own writing — never resolved silently.
  const [regenPrompt, setRegenPrompt] = useState(false);
  const regenPromptRef = useRef<HTMLDivElement | null>(null);
  const [rowMenu, setRowMenu] = useState<string | null>(null);
  const [drag, setDrag] = useState<{ list: ListKey; index: number } | null>(null);

  // ── diligence status — persisted per concept (`memo_diligence`); `details`
  //    (the Technical-detail disclosure) is UI-only and never persisted.
  const [dil, setDil] = useState<Record<string, DilState>>({});
  // ── session-local workspace state (as in the canonical prototype) ──────
  const [format, setFormat] = useState<MemoFormat>('Standard');
  const [sections, setSections] = useState<Sections>({ deal: true, thesis: true, hr: true, uw: true, scen: true, dil: true });
  const [ack, setAck] = useState(false);
  // Wave 5 — IC readiness IS the deal status (persisted, audited), never
  // local state: the card reflects `deal.status` and writes it back.
  const dealStatus = deal?.status ?? null;
  const icReady = dealStatus === 'IC Ready';
  const icDecided = dealStatus === 'IC Approved' || dealStatus === 'IC Not Approved';
  const [statusBusy, setStatusBusy] = useState(false);
  const [scenariosAvailable, setScenariosAvailable] = useState(false);

  const thesisRef = useRef<HTMLParagraphElement | null>(null);
  const rowRefs = useRef<Map<string, HTMLSpanElement>>(new Map());

  // Hydrate editors from persisted field_overrides once the deal is loaded.
  const hydratedRef = useRef(false);
  useEffect(() => {
    if (hydratedRef.current || !deal) return;
    const ov = (deal.field_overrides ?? {}) as Record<string, unknown>;
    if (typeof ov.memo_thesis === 'string') {
      setThesisText(ov.memo_thesis);
      setThesisEdited(!!ov.memo_thesis_edited);
    }
    const h = asPoints(ov.memo_highlights);
    if (h) setHighlights(h);
    const r = asPoints(ov.memo_risks);
    if (r) setRisks(r);
    if (
      ov.memo_recommendation_override === 'Proceed' ||
      ov.memo_recommendation_override === 'Proceed with Conditions' ||
      ov.memo_recommendation_override === 'Do Not Proceed'
    ) {
      setVerdictOverride(ov.memo_recommendation_override);
      // A verdict is a recorded decision only once explicitly confirmed. A
      // legacy row with a verdict but no `_confirmed` flag reads as pending.
      setVerdictConfirmed(ov.memo_recommendation_confirmed === true);
    }
    setHighlightsEdited(ov.memo_highlights_edited === true);
    setRisksEdited(ov.memo_risks_edited === true);
    setStamps({
      thesis: asStamp(ov.memo_thesis_run_id),
      highlights: asStamp(ov.memo_highlights_run_id),
      risks: asStamp(ov.memo_risks_run_id),
    });
    const persistedDil = asDiligence(ov.memo_diligence);
    if (persistedDil) setDil(persistedDil);
    hydratedRef.current = true;
  }, [deal]);

  // Persist a patch into deal.field_overrides (durable round-trip; the worker
  // reads these memo_* keys back via app/memo_overrides.py).
  //
  // Returns the write's promise so a caller that must not report "done" before
  // the round-trip lands (the regenerate affordance) can await it. Callers
  // that fire and forget simply ignore it.
  const persist = useCallback(
    (patch: Record<string, unknown>): Promise<void> => {
      if (!liveMode) return Promise.resolve(); // mock / preview deals edit locally only
      // The PATCH replaces the whole `field_overrides` map: without the row it would erase every saved override.
      if (!deal) return Promise.resolve();
      const next = { ...((deal.field_overrides ?? {}) as Record<string, unknown>), ...patch };
      return api.deals
        .update(dealId, { field_overrides: next })
        .then(() => refresh())
        .catch(() => {});
    },
    [liveMode, deal, dealId, refresh],
  );

  // ── effective (derived-or-overridden) values ───────────────────────────
  // The IC recommendation is a decision, not an inference: only a verdict the
  // analyst has selected AND confirmed is shown; otherwise the canonical
  // "Pending analyst decision". The model's inferred verdict lives on the
  // Model Assessment card only.
  const decidedVerdict: Verdict | null = verdictConfirmed && verdictOverride ? verdictOverride : null;
  // Phase 4.4 — a pending recommendation is a REFUSAL with a code, not a
  // loose string.
  //
  // The worker carries the authoritative value as ``recommendation_reason`` on
  // the MEMO ENVELOPE (`GET /deals/{id}/memo`, and `/memo/status`), not in
  // `field_overrides` — it is derived, never persisted. This tab does not load
  // that envelope, so rather than fetch one field we derive it from the SAME
  // two persisted keys the worker derives it from
  // (`memo_recommendation_override` + `memo_recommendation_confirmed`, already
  // in scope here as `verdictOverride` / `verdictConfirmed`), mirroring
  // `memo_overrides.ic_recommendation_reason`: a decision that was selected
  // AND confirmed has no refusal; anything else is `awaiting_analyst`.
  //
  // `REASONS.awaiting_analyst.label` IS the canonical `PENDING_DECISION`
  // string the memo body and the Excel export print, so the banner reads
  // identically to before.
  const recommendationReason: ReasonCode | null = useMemo(
    () => (verdictConfirmed && verdictOverride ? null : 'awaiting_analyst'),
    [verdictConfirmed, verdictOverride],
  );
  // Both outcomes of the derivation above print the canonical string:
  // `REASONS.awaiting_analyst.label` IS `PENDING_DECISION`.
  const pendingLabel = PENDING_DECISION;
  const recommendationLabel = decidedVerdict ?? pendingLabel;
  const effThesis = thesisText ?? rec?.thesis ?? '';
  // Memoised: both feed `current` (useCallback) below, so a fresh array per
  // render would re-create that callback on every render.
  const effHighlights: MemoPoint[] = useMemo(
    () => highlights ?? (rec ? rec.highlights.map((t) => ({ t, ai: true })) : []),
    [highlights, rec],
  );
  const effRisks: MemoPoint[] = useMemo(
    () => risks ?? (rec ? rec.risks.map((t) => ({ t, ai: true })) : []),
    [risks, rec],
  );

  // ── FON-54: is each drafted section provably the CURRENT underwriting? ──
  // `runSig` is read from the outputs the figures above came from, so the
  // comparison is between the prose and the very numbers on screen.
  // FON-138 — the drafted prose also quotes the deal's return targets, so a
  // target that is set or changed after the draft flags it like a new run does.
  const runId = useMemo(() => runSignature(outputs), [outputs]);
  const runSig = useMemo(() => {
    const targets = [metrics.targetIrr, metrics.targetMoic];
    const measured = targets.some((t) => t != null) ? `|targets:${targets.map((t) => t ?? '').join('/')}` : '';
    return runId && `${runId}${DRAFT_RULES}${measured}`;
  }, [runId, metrics.targetIrr, metrics.targetMoic]);
  // "Pinned" = prose persisted on the deal, which from that moment wins over
  // the live `rec` synthesis for ever. Empty prose pins nothing (it renders
  // no figure, and the worker's `has_memo_overrides` ignores it too).
  const pinned: Record<AiSectionKey, boolean> = {
    thesis: thesisText != null && thesisText.trim() !== '',
    highlights: highlights != null && highlights.length > 0,
    risks: risks != null && risks.length > 0,
  };
  const edited: Record<AiSectionKey, boolean> = {
    thesis: thesisEdited,
    highlights: highlightsEdited,
    risks: risksEdited,
  };
  const fresh: Record<AiSectionKey, Freshness> = {
    thesis: freshnessOf(pinned.thesis, stamps.thesis, runSig),
    highlights: freshnessOf(pinned.highlights, stamps.highlights, runSig),
    risks: freshnessOf(pinned.risks, stamps.risks, runSig),
  };
  const flaggedSections = AI_SECTION_ORDER.filter((k) => isFlagged(fresh[k]));

  /**
   * The stamp a section should carry after the analyst edits it.
   *
   * Curating a section that is derived-or-current snapshots THIS run's draft,
   * so the snapshot is anchored here. Curating one that is already flagged
   * does NOT make its figures current — editing a word in prose that quotes
   * last week's IRR leaves it quoting last week's IRR — so the old stamp
   * stands and the section stays flagged.
   */
  const anchorStamp = (k: AiSectionKey): string | null =>
    fresh[k] === 'derived' || fresh[k] === 'current' ? runSig : stamps[k];

  // ── list editing ───────────────────────────────────────────────────────
  const current = useCallback(
    (list: ListKey): MemoPoint[] => (list === 'highlights' ? effHighlights : effRisks),
    [effHighlights, effRisks],
  );
  /**
   * Commit one curated list.
   *
   * FON-54 root cause #2: this used to persist the list and nothing else. The
   * FIRST add / edit / delete / reorder froze the whole generated draft into
   * `field_overrides`, where `effHighlights = highlights ?? rec.highlights`
   * served it for ever — with no record of which run had produced it, so
   * nothing could ever notice it had gone out of date. The commit now carries
   * both facts: this is the analyst's list, and this is the run it describes.
   */
  const commitList = (list: ListKey, next: MemoPoint[]) => {
    const key: AiSectionKey = list;
    if (list === 'highlights') { setHighlights(next); setHighlightsEdited(true); }
    else { setRisks(next); setRisksEdited(true); }
    const stamp = anchorStamp(key);
    setStamps((s) => ({ ...s, [key]: stamp }));
    void persist({
      [AI_CONTENT_KEY[key]]: next,
      [AI_EDITED_KEY[key]]: true,
      [AI_RUN_KEY[key]]: stamp,
    });
  };
  const moveItem = (list: ListKey, i: number, dir: -1 | 1) => {
    const arr = current(list).slice();
    const j = i + dir;
    if (j < 0 || j >= arr.length) return;
    [arr[i], arr[j]] = [arr[j], arr[i]];
    commitList(list, arr);
    setRowMenu(null);
  };
  const removeItem = (list: ListKey, i: number) => {
    commitList(list, current(list).filter((_, k) => k !== i));
    setRowMenu(null);
  };
  const addItem = (list: ListKey) => {
    const label = list === 'highlights' ? 'New highlight — click to write.' : 'New risk — click to write.';
    commitList(list, current(list).concat([{ t: label, ai: false }]));
  };
  const editItemText = (list: ListKey, i: number, text: string) => {
    const arr = current(list).slice();
    if (!arr[i] || arr[i].t === text) return;
    arr[i] = { ...arr[i], t: text };
    commitList(list, arr);
  };
  const focusRow = (key: string) => {
    setRowMenu(null);
    requestAnimationFrame(() => {
      const el = rowRefs.current.get(key);
      if (el) {
        el.focus();
        const sel = window.getSelection?.();
        if (sel) {
          const range = document.createRange();
          range.selectNodeContents(el);
          range.collapse(false);
          sel.removeAllRanges();
          sel.addRange(range);
        }
      }
    });
  };
  const onDrop = (list: ListKey, index: number) => {
    if (!drag || drag.list !== list || drag.index === index) {
      setDrag(null);
      return;
    }
    const arr = current(list).slice();
    const [moved] = arr.splice(drag.index, 1);
    arr.splice(index, 0, moved);
    commitList(list, arr);
    setDrag(null);
  };

  // ── thesis editing ─────────────────────────────────────────────────────
  const toggleThesisEdit = () => {
    if (thesisEditing) {
      const text = thesisRef.current?.textContent?.trim() ?? effThesis;
      setThesisText(text);
      const stamp = anchorStamp('thesis');
      setStamps((s) => ({ ...s, thesis: stamp }));
      void persist({ memo_thesis: text, memo_thesis_edited: thesisEdited, memo_thesis_run_id: stamp });
    }
    setThesisEditing((e) => !e);
  };
  const onThesisInput = () => {
    if (!thesisEdited) setThesisEdited(true);
  };

  // ── FON-54: regenerate the AI-drafted narrative as ONE SET ─────────────
  //
  // The defect this replaces: `regenThesis` redrafted the thesis alone, so a
  // regenerate left the memo holding a current thesis beside highlights and
  // risks from the previous underwriting. There is now a single action over
  // all three sections, applied in a single `persist()` patch — they cannot
  // half-land, and they cannot end up anchored to different runs.

  /** Sections whose prose is the analyst's own writing, not a draft. */
  const analystOwned = AI_SECTION_ORDER.filter((k) => edited[k] && pinned[k]);

  /**
   * The analyst states that their own wording holds for this run: the one way to
   * clear the flag without losing the words. Never offered on an unedited draft.
   */
  const markChecked = (k: AiSectionKey) => {
    if (!runSig) {
      toast('The current run cannot be identified yet. Run the model, then try again.', { type: 'info' });
      return;
    }
    setStamps((s) => ({ ...s, [k]: runSig }));
    void persist({ [AI_RUN_KEY[k]]: runSig });
  };

  /**
   * Redraft the narrative from the current run.
   *
   * `keep-edits` leaves analyst-owned sections exactly as they are — with
   * their ORIGINAL stamp, so they keep being flagged. Keeping someone's words
   * is not the same as certifying their figures.
   */
  const applyRegenerate = async (mode: 'replace' | 'keep-edits'): Promise<void> => {
    if (!rec) return;
    setRegenPrompt(false);
    setRegenerating(true);
    const keep = (k: AiSectionKey): boolean => mode === 'keep-edits' && edited[k] && pinned[k];
    const patch: Record<string, unknown> = {};
    const nextStamps = { ...stamps };
    const stampSection = (k: AiSectionKey, content: unknown) => {
      nextStamps[k] = runSig;
      patch[AI_CONTENT_KEY[k]] = content;
      patch[AI_EDITED_KEY[k]] = false;
      patch[AI_RUN_KEY[k]] = runSig;
    };
    if (!keep('thesis')) {
      setThesisText(rec.thesis);
      setThesisEdited(false);
      setThesisEditing(false);
      stampSection('thesis', rec.thesis);
    }
    if (!keep('highlights')) {
      const next = rec.highlights.map((t) => ({ t, ai: true }));
      setHighlights(next);
      setHighlightsEdited(false);
      stampSection('highlights', next);
    }
    if (!keep('risks')) {
      const next = rec.risks.map((t) => ({ t, ai: true }));
      setRisks(next);
      setRisksEdited(false);
      stampSection('risks', next);
    }
    setStamps(nextStamps);
    try {
      await persist(patch);
    } finally {
      setRegenerating(false);
    }
  };

  /** The Regenerate affordance — asks first when it would destroy prose. */
  const regenerateNarrative = () => {
    if (!rec || regenerating) return;
    if (inPlaceUnread) {
      toast('Still reading the STR report for this memo. Try again in a moment.', { type: 'info' });
      return;
    }
    if (analystOwned.length) {
      setRegenPrompt(true);
      // Opened from the thesis card, the prompt renders above the fold — take
      // the reader to the question rather than appearing to do nothing.
      requestAnimationFrame(() => regenPromptRef.current?.scrollIntoView?.({ block: 'center' }));
      return;
    }
    void applyRegenerate('replace');
  };

  // ── verdict — select, then confirm; both persisted ─────────────────────
  const selectVerdict = (v: Verdict) => {
    setVerdictOverride(v);
    setVerdictConfirmed(false);
    setRecMenuOpen(false);
    persist({ memo_recommendation_override: v, memo_recommendation_confirmed: false });
  };
  const toggleConfirm = () => {
    if (!verdictOverride) return; // nothing selected — nothing to confirm
    const next = !verdictConfirmed;
    setVerdictConfirmed(next);
    setRecMenuOpen(false);
    persist({ memo_recommendation_override: verdictOverride, memo_recommendation_confirmed: next });
  };

  // ── diligence (one item per business concept, from the consolidated flags) ──
  //    The rule set lives in lib/diligenceRows.ts (one implementation; the
  //    memo PDF prints the same rows from its Python port, pinned by
  //    __tests__/diligenceRowsParity.test.ts). The rows carry the analyst's
  //    persisted status so the headline and the open-critical count read it.
  const dilItems: DiligenceRow[] = useMemo(
    () => buildDiligenceRows(variance.flags ?? [], dil),
    [variance.flags, dil],
  );

  const dilStatus = (id: string): DilState => dil[id] ?? { status: 'Open', details: false };
  const openCritical = openCriticalCount(dilItems);
  // Resolve / Accept / Reopen — persisted per concept so IC readiness (and the
  // Excel export) read the same status after a reload.
  const setDilStatus = (id: string, status: DilStatus) => {
    const next: Record<string, DilState> = {
      ...dil,
      [id]: { ...(dil[id] ?? {}), status, updated_at: new Date().toISOString(), details: false },
    };
    setDil(next);
    persist({ memo_diligence: serializeDiligence(next) });
  };
  const toggleDilDetails = (id: string) =>
    setDil((s) => ({ ...s, [id]: { ...(s[id] ?? { status: 'Open' }), details: !(s[id]?.details) } }));

  // ── IC-readiness checklist ─────────────────────────────────────────────
  const checklist = useMemo(() => {
    const items: { label: string; ok: boolean }[] = [
      { label: 'Base model run complete', ok: metrics.hasModel },
      { label: 'Required underwriting sections complete', ok: metrics.purchasePrice != null && metrics.noi != null },
      { label: 'Returns calculated', ok: metrics.leveredIrr != null || metrics.equityMultiple != null },
      { label: scenariosAvailable ? 'Scenario analysis available' : 'Scenario analysis not yet available', ok: scenariosAvailable },
      {
        label: openCritical
          ? `${openCritical} critical diligence item${openCritical === 1 ? '' : 's'} unresolved${ack ? ' (acknowledged)' : ''}`
          : 'Critical diligence items resolved',
        ok: openCritical === 0,
      },
      { label: verdictConfirmed ? 'IC recommendation confirmed by analyst' : 'IC recommendation pending analyst decision', ok: verdictConfirmed },
    ];
    return items;
  }, [metrics, scenariosAvailable, openCritical, ack, verdictConfirmed]);
  const blockers = checklist.filter((c) => !c.ok).length;
  const canMark = blockers === 0 || (openCritical > 0 && ack);
  // Mark → IC Ready; Undo → back to In Progress. Never offered at an IC
  // outcome (the button is not rendered). The write carries the status this
  // card shows, so a stale card is refused (409 status_changed) rather than
  // overwrite a newer status; either way every view of the deal re-reads it.
  // The worker gates IC Ready on a completed run with no failed engine and
  // refuses with its own sentence, shown verbatim.
  const toggleIcReady = async () => {
    if (statusBusy || icDecided || !liveMode) return;
    if (!icReady && !canMark) return;
    const next = icReady ? 'In Progress' : 'IC Ready';
    setStatusBusy(true);
    try {
      await setDealStatus(dealId, next, isProjectStatus(dealStatus) ? dealStatus : null);
      toast(icReady ? 'IC Ready undone — status set to In Progress' : 'Marked as IC Ready', { type: 'success' });
    } catch (err) {
      toast(`Couldn't change the status — ${userMessage(err)}`, { type: 'error' });
    } finally {
      setStatusBusy(false);
    }
  };

  // ── deal snapshot (per-figure provenance dots) ─────────────────────────
  interface Snap {
    label: string;
    value: string;
    state: ValueState;
    src: string;
    /** Engine + dotted output path — the lineage graph's node id for this
     *  figure ("kpi:returns.levered_irr"). Phase 2.4. */
    engine: string;
    path: string;
    /** FON-122 — the figure(s) behind a derived tile, printed under the value (the entry NOI behind the cap, the T-12 NOI behind the in-place cap). */
    sub?: string[];
  }
  const overriddenPP = (deal?.field_overrides ?? {})['purchase_price'] != null;
  const snapshot: Snap[] = [
    { label: 'Purchase Price', value: mm(metrics.purchasePrice), state: provState('capital', 'purchase_price', overriddenPP ? 'assumption' : 'linked'), src: 'CAPEX', engine: 'capital', path: 'purchase_price' },
    { label: 'Price / Key', value: perKeyK(metrics.pricePerKey), state: provState('capital', 'price_per_key', 'calculated'), src: 'CAPEX', engine: 'capital', path: 'price_per_key' },
    { label: 'RevPAR', value: whole$(metrics.revpar), state: provState('revenue', 'years.0.revpar', 'linked'), src: 'P&L / Future P&L', engine: 'revenue', path: 'years.0.revpar' },
    // FON-59 #1 — `metrics.noi` reads `noi_institutional` first (NOI before the
    // FF&E reserve, the canonical bare-"NOI" basis), so the provenance popover
    // must point at THAT field, not the after-reserve `noi` it used to explain.
    { label: 'NOI (Y1)', value: mm(metrics.noi), state: provState('expense', 'years.0.noi_institutional', 'calculated'), src: 'P&L / Future P&L', engine: 'expense', path: 'years.0.noi_institutional' },
    // FON-122 (Sam, 2026-11-26) — the cap shows the entry NOI it is struck on and
    // its basis, so an 8.3% cap beside a lower NOI (Y1) reads as intended.
    // Review 2026-11-27 — the basis is attached only when the run published
    // that entry NOI; a cap that fell back to the projected Year 1 ÷ price says
    // so (and asks for a re-run) rather than printing "Entry NOI —" under a
    // basis it was not struck on. A refused cap (n/a) points at yield on cost.
    // QA round 6 (Sam, 2026-12-11) — ONE name: the tile is called what the PDF
    // and the workbook call it ("Entry Cap (Year 1, undisplaced)" on a held-index
    // run, the projected / earlier-run / bare variants otherwise), via the same
    // chooser the worker's `entry_cap_label` uses. It used to say "Going-In Cap Rate".
    {
      label: entryCapLabel(metrics), value: metrics.capNa ?? pctOr(metrics.capRate, 2),
      state: provState('capital', 'entry_cap_rate', 'calculated'), src: 'CAPEX', engine: 'capital', path: 'entry_cap_rate',
      sub: entryCapSub(metrics),
    },
    // FON-122 — the in-place (T-12) cap beside it: the T-12's own NOI before
    // reserve ÷ price; "—" when the statement states none. The dated flag rides
    // along when the T-12 is out of date for an entry cap.
    {
      label: IN_PLACE_CAP_LABEL, value: pctOr(metrics.inPlaceCap, 2),
      state: metrics.inPlaceCap != null ? provState('expense', 't12_ebitda', 'calculated') : 'awaiting_data',
      src: 'P&L / Historical P&L', engine: 'expense', path: 't12_ebitda',
      sub: [`T-12 NOI ${mm(metrics.t12Ebitda)}`, metrics.t12OutOfDate ?? IN_PLACE_CAP_SUB],
    },
    { label: 'Levered IRR', value: pctOr(metrics.leveredIrr), state: provState('returns', 'levered_irr', 'calculated'), src: 'Returns', engine: 'returns', path: 'levered_irr' },
    { label: 'Equity Multiple', value: xMult(metrics.equityMultiple), state: provState('returns', 'equity_multiple', 'calculated'), src: 'Returns', engine: 'returns', path: 'equity_multiple' },
    { label: 'DSCR (Y1)', value: xMult(metrics.dscr), state: provState('debt', 'year_one_dscr', 'calculated'), src: 'Financing', engine: 'debt', path: 'year_one_dscr' },
    { label: 'Hold Period', value: metrics.holdYears != null ? `${metrics.holdYears} years` : '—', state: provState('returns', 'hold_years', 'assumption'), src: 'CAPEX', engine: 'returns', path: 'hold_years' },
  ];

  // ── underwriting summary groups ────────────────────────────────────────
  // FON-67 §1 / FON-54 §3 — each group links to the SUB-TAB that holds the
  // figures it summarizes (`?tab=<tab>&sub=<slug>`), not just the module.
  const uwGroups: { title: string; link: string; tab: string; sub: string; rows: [string, string][] }[] = [
    {
      title: 'Operating', link: 'View P&L →', tab: 'pl', sub: 'projections',
      rows: [
        ['RevPAR', whole$(metrics.revpar)],
        ['Revenue (Y1)', mm(metrics.totalRevenue)],
        ['NOI (Y1)', mm(metrics.noi)],
        ['NOI Margin', pctOr(metrics.noiMargin, 0)],
      ],
    },
    {
      title: 'Capitalization', link: 'View CAPEX →', tab: 'investment', sub: 'sources-and-uses',
      rows: [
        ['Purchase Price', mm(metrics.purchasePrice)],
        // FON-122 — the two caps, each with the NOI it is struck on; "—" when unsourced.
        // Review 2026-11-27 — no "Entry NOI —" beside a cap on the projected Year 1.
        [entryCapLabel(metrics), entryCapRow(metrics)],
        [IN_PLACE_CAP_LABEL, `${pctOr(metrics.inPlaceCap, 2)} · T-12 NOI ${mm(metrics.t12Ebitda)}`],
        ['Renovation / CapEx', mm(metrics.renovation)],
        ['Total Project Cost', mm(metrics.totalCost)],
        ['Initial Equity', mm(metrics.equity)],
      ],
    },
    {
      title: 'Debt', link: 'View Financing →', tab: 'debt', sub: 'debt-overview',
      rows: [
        ['Loan Amount', mm(metrics.loanAmount)],
        ['LTV', metrics.loanAmount != null && metrics.purchasePrice ? pctOr(metrics.loanAmount / metrics.purchasePrice, 0) : '—'],
        ['Interest Rate', pctOr(metrics.interestRate, 2)],
        ['DSCR (Y1)', xMult(metrics.dscr)],
      ],
    },
    {
      // R-061 — Returns is Overview's Returns section now.
      title: 'Returns', link: 'View Returns →', tab: 'overview', sub: 'returns-summary',
      rows: [
        ['Unlevered IRR', pctOr(metrics.unleveredIrr)],
        ['Levered IRR', pctOr(metrics.leveredIrr)],
        ['Equity Multiple', xMult(metrics.equityMultiple)],
        ['Hold Period', metrics.holdYears != null ? `${metrics.holdYears} years` : '—'],
      ],
    },
  ];

  const configSummary = `${format} · ${Object.values(sections).filter(Boolean).length} of 6 sections`;
  const formatNote: Record<MemoFormat, string> = {
    Condensed: 'Condensed — key metrics + recommendation',
    Standard: 'Standard — standard IC format',
    Expanded: 'Expanded — full detail + appendix',
  };
  const dilSummaryColor = openCritical ? RED : GREEN;
  const dilSummary = diligenceSummary(openCritical);

  // ═══════════════════════════ render ═════════════════════════════════════
  return (
    <div style={{ maxWidth: 1320, fontFamily: 'inherit' }} onClick={() => { setRecMenuOpen(false); setRowMenu(null); }}>
      {/* Intro — the decision-workspace framing (canonical intro card). */}
      <div style={{ ...card(), padding: '12px 16px', marginBottom: 14, display: 'flex', flexDirection: 'column', gap: 3 }}>
        <span style={{ fontSize: 13.5, fontWeight: 700, color: palette.ink }}>IC Memo</span>
        <span style={{ fontSize: 12.5, color: palette.textSecondary, lineHeight: 1.55, maxWidth: 960 }}>
          The decision workspace: the recommendation, the case for it, the risks against it, and the deliverables the
          committee needs. Every figure is the canonical Base Case — nothing is underwritten here.
        </span>
      </div>

      {dealUnread ? (
        <div data-testid="memo-deal-unread" role="status" style={{ ...card(), padding: '28px 24px', textAlign: 'center', fontSize: 12.5, color: palette.textSecondary }}>
          {dealError ? 'The deal could not be read, so the memo is not shown. Reload the page to try again.' : 'Reading the deal…'}
        </div>
      ) : !rec ? (
        <PendingBanner metrics={metrics} />
      ) : (
        <>
          {/* ── FON-54: the narrative and the figures must describe one run ── */}
          <MemoNarrativeStaleBanner
            sections={flaggedSections}
            freshness={fresh}
            regenerating={regenerating}
            onRegenerate={regenerateNarrative}
            analystOwned={analystOwned}
            onChecked={markChecked}
          />
          {regenPrompt && (
            <div ref={regenPromptRef}>
              <RegenerateConfirm
                sections={analystOwned}
                busy={regenerating}
                onReplace={() => { void applyRegenerate('replace'); }}
                onKeep={() => { void applyRegenerate('keep-edits'); }}
                onCancel={() => setRegenPrompt(false)}
              />
            </div>
          )}

          {/* ── Navy banner: identity · model assessment · IC recommendation ── */}
          <div
            style={{
              background: NAVY, borderRadius: 10, padding: '20px 24px', display: 'flex',
              justifyContent: 'space-between', alignItems: 'flex-start', gap: 32, flexWrap: 'wrap', marginBottom: 2,
            }}
          >
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5, minWidth: 0 }}>
              <span style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.1em', color: '#8b93a7', textTransform: 'uppercase' }}>
                Investment Committee Memo
              </span>
              <span style={{ fontSize: 23, fontWeight: 600, color: '#fff' }}>{metrics.propertyName}</span>
              <span style={{ fontSize: 12, color: '#9fb2df' }}>
                {[metrics.location, metrics.keys != null ? `${metrics.keys} keys` : null, metrics.propertyType]
                  .filter(Boolean)
                  .join('  ·  ') || 'Deal summary'}
              </span>
              {project.name && project.name !== metrics.propertyName && (
                <span style={{ fontSize: 11, color: '#6b7794' }}>Project: {project.name}</span>
              )}
            </div>
            <div style={{ display: 'flex', gap: 34, flexWrap: 'wrap' }}>
              {/* Model assessment — auto-derived from the numbers. */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.08em', color: '#8b93a7', textTransform: 'uppercase' }}>
                  Model assessment
                </span>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 16, fontWeight: 600, color: TONE_COLOR[rec.tone] }}>
                  <span style={{ width: 8, height: 8, borderRadius: '50%', background: TONE_COLOR[rec.tone], display: 'inline-block' }} />
                  {rec.verdict == null && (metrics.targetIrr != null || metrics.targetMoic != null) ? 'Not assessed' : ASSESS_LABEL[rec.tone]}
                </span>
                <span style={{ fontSize: 10.5, color: '#6b7794', maxWidth: 220, lineHeight: 1.45 }}>
                  {assessmentLine(metrics)}
                </span>
                <span style={{ fontSize: 10.5, color: '#6b7794', maxWidth: 220, lineHeight: 1.45 }}>
                  {rec.verdict != null
                    ? `Model-inferred: ${rec.verdict} — the model's assessment, not the IC decision`
                    : metrics.targetIrr == null && metrics.targetMoic == null
                      ? 'Set Target LIRR or Target MOIC on Overview → Investment Profile for a model verdict'
                      : 'The run published no figure to measure against the target'}
                </span>
              </div>
              {/* IC recommendation — a DECISION: select a verdict, then confirm. */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, position: 'relative' }}>
                <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.08em', color: '#8b93a7', textTransform: 'uppercase' }}>
                  IC recommendation
                </span>
                <span
                  role="button"
                  tabIndex={0}
                  aria-haspopup="listbox"
                  aria-expanded={recMenuOpen}
                  onClick={(e) => { e.stopPropagation(); setRecMenuOpen((o) => !o); }}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 16, fontWeight: 600, color: decidedVerdict ? '#fff' : '#c8cbd6', cursor: 'pointer' }}
                >
                  {decidedVerdict ? recommendationLabel : (
                    // The refusal wears its reason: same words, now with the
                    // ontology's own explanation of what "pending" means.
                    <Refused
                      reason={recommendationReason}
                      testId="ic-recommendation-refusal"
                      // The label is the verdict dropdown's own trigger text —
                      // keep its pointer cursor, don't swap in `help`.
                      style={{ cursor: 'inherit' }}
                    >
                      {recommendationLabel}
                    </Refused>
                  )}
                  <span style={{ fontSize: 11, color: '#8b93a7' }}>⌄</span>
                </span>
                <span style={{ fontSize: 10.5, color: verdictConfirmed ? '#7fbf9a' : '#c8a86b' }}>
                  {verdictConfirmed
                    ? '✓ Analyst confirmed'
                    : verdictOverride
                      ? `${verdictOverride} selected — confirm to record the decision`
                      : 'Select a verdict, then confirm to record the decision'}
                </span>
                {recMenuOpen && (
                  <div
                    role="listbox"
                    onClick={(e) => e.stopPropagation()}
                    style={{
                      position: 'absolute', top: 62, right: 0, zIndex: 30, background: '#fff', border: '1px solid #e2e1dc',
                      borderRadius: 8, boxShadow: '0 10px 26px rgba(0,0,0,.18)', padding: 5, width: 230, display: 'flex', flexDirection: 'column',
                    }}
                  >
                    {(['Proceed', 'Proceed with Conditions', 'Do Not Proceed'] as Verdict[]).map((label) => (
                      <div
                        key={label}
                        role="option"
                        aria-selected={label === verdictOverride}
                        onClick={() => selectVerdict(label)}
                        style={{
                          display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5, color: palette.ink,
                          fontWeight: label === verdictOverride ? 600 : 400, padding: '8px 9px', borderRadius: 5, cursor: 'pointer',
                        }}
                      >
                        <span style={{ width: 11 }}>{label === verdictOverride ? '✓' : ''}</span>
                        {label}
                      </div>
                    ))}
                    <div
                      role="button"
                      aria-disabled={!verdictOverride}
                      onClick={toggleConfirm}
                      style={{
                        borderTop: '1px solid #f2f1ec', marginTop: 4, padding: '8px 9px', fontSize: 12, fontWeight: 600,
                        color: verdictOverride ? LINK : palette.textMuted, cursor: verdictOverride ? 'pointer' : 'not-allowed',
                      }}
                    >
                      {verdictConfirmed ? 'Withdraw confirmation' : 'Confirm recommendation'}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>

          {/* ── Deal snapshot (attached under the banner) ── */}
          {sections.deal && (
            <div style={{ ...card(), borderTop: 'none', borderRadius: '0 0 10px 10px', padding: '14px 24px 16px', marginBottom: 16 }}>
              <HeaderRow title="Deal snapshot" note="Base Case · Latest model run" />
              <div style={{ display: 'grid', gridTemplateColumns: `repeat(${snapshot.length}, 1fr)`, gap: 0 }}>
                {snapshot.map((m, i) => (
                  <SnapshotTile key={m.label} m={m} first={i === 0} dealId={dealId} />
                ))}
              </div>
              {/* FON-130 — why the two caps above differ, in the engine's own words. */}
              <EntryNoiDisclosure outputs={outputs} style={{ marginTop: 12 }} />
            </div>
          )}

          {/* ── Investment Thesis (editable) ── */}
          {sections.thesis && (
            <div style={{ ...card(), marginBottom: 16 }}>
              <div style={{ padding: '12px 18px', borderBottom: '1px solid #f2f1ec', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
                <span style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <span style={{ fontSize: 13.5, fontWeight: 700, color: palette.ink }}>Investment Thesis</span>
                  <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.06em', color: LINK, background: '#eef2fb', border: '1px solid #dbe3f5', borderRadius: 4, padding: '2px 6px' }}>
                    {thesisEdited ? 'Analyst edited' : 'AI drafted'}
                  </span>
                  {isFlagged(fresh.thesis) && (
                    <span
                      data-testid="memo-stale-thesis"
                      title={REASONS.stale_run.explanation}
                      style={staleChip()}
                    >
                      {FRESHNESS_CHIP[fresh.thesis as 'stale' | 'unknown']}
                    </span>
                  )}
                </span>
                <span style={{ display: 'flex', gap: 14, alignItems: 'center' }}>
                  <span role="button" tabIndex={0} onClick={toggleThesisEdit} style={{ fontSize: 11.5, color: LINK, fontWeight: 600, cursor: 'pointer' }}>
                    {thesisEditing ? 'Done editing' : 'Edit'}
                  </span>
                  <span
                    role="button"
                    tabIndex={0}
                    onClick={regenerateNarrative}
                    title="Redrafts the Investment Thesis, Key highlights and Key risks together, from the current model run"
                    style={{ fontSize: 11.5, color: palette.textSecondary, cursor: 'pointer' }}
                  >
                    {regenerating ? 'Regenerating…' : 'Regenerate all'}
                  </span>
                </span>
              </div>
              <div style={{ padding: '16px 18px' }}>
                <p
                  ref={thesisRef}
                  contentEditable={thesisEditing}
                  suppressContentEditableWarning
                  onInput={onThesisInput}
                  aria-label="Investment thesis"
                  style={{
                    margin: 0, fontSize: 13.5, lineHeight: 1.75, color: palette.hoverInk,
                    background: thesisEditing ? '#fbfbf9' : 'transparent', padding: thesisEditing ? '10px 12px' : 0,
                    borderRadius: 6, outline: 'none',
                  }}
                >
                  {effThesis}
                </p>
                <div style={{ fontSize: 11, color: palette.textFaint, marginTop: 10 }}>
                  Narrative only — editing this text never changes an underwriting assumption.
                </div>
              </div>
            </div>
          )}

          {/* ── Highlights / Risks (drag-reorderable, editable) ── */}
          {sections.hr && (
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16, marginBottom: 16 }}>
              <MemoList
                title="Key highlights"
                titleColor={GREEN}
                items={effHighlights}
                freshness={fresh.highlights}
                reading={inPlaceUnread && !pinned.highlights}
                listKey="highlights"
                rowMenu={rowMenu}
                setRowMenu={setRowMenu}
                rowRefs={rowRefs}
                onMove={moveItem}
                onRemove={removeItem}
                onAdd={addItem}
                onEditText={editItemText}
                onFocusRow={focusRow}
                drag={drag}
                setDrag={setDrag}
                onDropAt={onDrop}
              />
              <MemoList
                title="Key risks & considerations"
                titleColor={AMBER}
                items={effRisks}
                freshness={fresh.risks}
                listKey="risks"
                rowMenu={rowMenu}
                setRowMenu={setRowMenu}
                rowRefs={rowRefs}
                onMove={moveItem}
                onRemove={removeItem}
                onAdd={addItem}
                onEditText={editItemText}
                onFocusRow={focusRow}
                drag={drag}
                setDrag={setDrag}
                onDropAt={onDrop}
              />
            </div>
          )}

          {/* ── Underwriting summary (read-only, consumed from Base Case) ── */}
          {sections.uw && (
            <div style={{ ...card(), marginBottom: 16 }}>
              <HeaderRow title="Underwriting summary" note="Read-only · consumed from the Base Case" divider />
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)' }}>
                {uwGroups.map((grp, i) => (
                  <div key={grp.title} style={{ padding: '11px 16px 12px', borderLeft: i === 0 ? 'none' : '1px solid #f2f1ec' }}>
                    <div style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.07em', color: palette.textFaint, textTransform: 'uppercase', marginBottom: 2 }}>
                      {grp.title}
                    </div>
                    {grp.rows.map(([label, value]) => (
                      <div key={label} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, fontSize: 12.5, minHeight: 34, padding: '5px 0', borderBottom: '1px solid #f7f6f3' }}>
                        <span style={{ color: '#7c8088', flex: 1, minWidth: 0, lineHeight: 1.25 }}>{label}</span>
                        <span style={{ color: palette.ink, fontWeight: 500, fontVariantNumeric: 'tabular-nums', flexShrink: 0 }}>{value}</span>
                      </div>
                    ))}
                    <Link href={`/projects/${dealId}?tab=${grp.tab}&sub=${grp.sub}`} style={{ display: 'inline-block', fontSize: 11, color: LINK, fontWeight: 600, paddingTop: 9, textDecoration: 'none' }}>
                      {grp.link}
                    </Link>
                  </div>
                ))}
              </div>
              {/* FON-118 — returns by exit year, compact. A run without the
                  schedule names the missing field; no row is borrowed. */}
              <div data-testid="ic-memo-exit-schedule" style={{ borderTop: '1px solid #f2f1ec', padding: '11px 16px 12px' }}>
                <div style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.07em', color: palette.textFaint, textTransform: 'uppercase', marginBottom: 6 }}>
                  {EXIT_SCHEDULE_TITLE}
                </div>
                {returnsHead.hasExitSchedule ? (
                  <ExitScheduleTable rows={returnsHead.exitSchedule} dealYears={projectionDealYears} compact traced={false} />
                ) : (
                  <div title={EXIT_SCHEDULE_MISSING} data-unavailable="true" style={{ fontSize: 12, color: palette.textMuted, lineHeight: 1.5 }}>
                    <span style={{ color: palette.textFaint, marginRight: 6 }}>—</span>
                    <span>{EXIT_SCHEDULE_MISSING}</span>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* ── Scenario summary ── */}
          {sections.scen && (
            <ScenarioSummary dealId={dealId} isMock={isMock} onLoaded={setScenariosAvailable} />
          )}

          {/* ── Diligence & open items ── */}
          {sections.dil && (
            <div style={{ ...card(), marginBottom: 16 }}>
              <div style={{ padding: '11px 16px', borderBottom: '1px solid #f2f1ec', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <span style={eyebrow()}>Diligence &amp; open items</span>
                <span style={{ display: 'flex', alignItems: 'center', gap: 7, fontSize: 11, fontWeight: 600, color: dilSummaryColor }}>
                  <span style={{ width: 7, height: 7, borderRadius: '50%', background: dilSummaryColor, display: 'inline-block' }} />
                  {dilSummary}
                </span>
              </div>
              {dilItems.length === 0 ? (
                <div style={{ padding: '16px', fontSize: 12.5, color: palette.textSecondary }}>
                  No open diligence flags. Broker-vs-T-12 variance items surface here as the model detects them.
                </div>
              ) : (
                dilItems.map((d) => {
                  const st = dilStatus(d.id);
                  const open = d.status === 'Open';
                  const sevColor = d.severity === 'Critical' ? RED : AMBER;
                  return (
                    <div key={d.id} style={{ padding: '13px 16px', borderBottom: '1px solid #f7f6f3', display: 'flex', gap: 14, alignItems: 'flex-start' }}>
                      <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.05em', textTransform: 'uppercase', color: sevColor, background: d.severity === 'Critical' ? 'oklch(97% 0.03 30)' : 'oklch(97% 0.03 75)', border: `1px solid ${d.severity === 'Critical' ? 'oklch(88% 0.06 30)' : 'oklch(90% 0.05 75)'}`, borderRadius: 4, padding: '3px 7px', whiteSpace: 'nowrap', marginTop: 1 }}>
                        {d.severity}
                      </span>
                      <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <span style={{ fontSize: 13, fontWeight: 600, color: open ? palette.ink : palette.eyebrow }}>{d.headline}</span>
                        <span style={{ fontSize: 12.5, color: palette.textSecondary, lineHeight: 1.6 }}>{d.body}</span>
                        <span style={{ fontSize: 11.5, color: palette.eyebrow }}>{d.impact}</span>
                        {open ? (
                          <span style={{ display: 'flex', gap: 16, alignItems: 'center', paddingTop: 4, flexWrap: 'wrap' }}>
                            {/* FON-54 §3 (Sam, 09-11): "Review source currently
                                routes to the general Data Room rather than the
                                specific evidence behind the exception."  A
                                diligence item IS a broker-vs-T-12 variance
                                flag, and that comparison — both figures, the
                                rule and the cited page — lives on Analysis →
                                Broker Variance. Land on the sub-tab that holds
                                the value, not on the deal's landing page. */}
                            <Link
                              href={`/projects/${dealId}?tab=analysis&sub=variance`}
                              style={{ fontSize: 11.5, color: LINK, fontWeight: 600, cursor: 'pointer', textDecoration: 'none' }}
                            >
                              Review source →
                            </Link>
                            <span role="button" tabIndex={0} onClick={() => setDilStatus(d.id, 'Resolved')} style={{ fontSize: 11.5, color: LINK, fontWeight: 600, cursor: 'pointer' }}>Resolve</span>
                            <span role="button" tabIndex={0} onClick={() => setDilStatus(d.id, 'Accepted')} style={{ fontSize: 11.5, color: palette.textSecondary, cursor: 'pointer' }}>Accept variance</span>
                            <span role="button" tabIndex={0} onClick={() => toggleDilDetails(d.id)} style={{ fontSize: 11.5, color: palette.textMuted, cursor: 'pointer' }}>
                              {st.details ? 'Hide technical detail' : 'Technical detail'}
                            </span>
                          </span>
                        ) : (
                          <span style={{ display: 'flex', gap: 16, alignItems: 'center', paddingTop: 4, flexWrap: 'wrap' }}>
                            <span role="button" tabIndex={0} onClick={() => setDilStatus(d.id, 'Open')} style={{ fontSize: 11.5, color: palette.textSecondary, cursor: 'pointer' }}>Reopen</span>
                            <span role="button" tabIndex={0} onClick={() => toggleDilDetails(d.id)} style={{ fontSize: 11.5, color: palette.textMuted, cursor: 'pointer' }}>
                              {st.details ? 'Hide technical detail' : 'Technical detail'}
                            </span>
                          </span>
                        )}
                        {st.details && (
                          <div style={{ background: '#fbfbf9', border: '1px solid #f0efeb', borderRadius: 6, padding: '9px 11px', marginTop: 6, fontSize: 11, color: palette.eyebrow, lineHeight: 1.6, fontFamily: 'ui-monospace,SFMono-Regular,Menlo,monospace', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                            {d.raw}
                          </div>
                        )}
                      </div>
                      <span style={{ fontSize: 11, fontWeight: 600, color: open ? AMBER : GREEN, whiteSpace: 'nowrap', marginTop: 2 }}>{st.status}</span>
                    </div>
                  );
                })
              )}
            </div>
          )}

          {/* ── Configure IC memo ── */}
          <div style={{ ...card(), marginBottom: 16 }}>
            <HeaderRow title="Configure IC memo" note={configSummary} divider />
            <div style={{ padding: '13px 16px', display: 'grid', gridTemplateColumns: '300px 1fr', gap: 24, alignItems: 'start' }}>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.07em', color: palette.textFaint, textTransform: 'uppercase' }}>Memo format</span>
                <div style={{ display: 'inline-flex', border: '1px solid #e2e1dc', borderRadius: 6, overflow: 'hidden', width: 'fit-content' }}>
                  {(['Condensed', 'Standard', 'Expanded'] as MemoFormat[]).map((f) => {
                    const on = f === format;
                    return (
                      <button
                        key={f}
                        type="button"
                        onClick={() => setFormat(f)}
                        style={{ fontFamily: 'inherit', fontSize: 12, fontWeight: on ? 700 : 500, padding: '6px 14px', border: 'none', borderRight: '1px solid #e2e1dc', background: on ? NAVY : '#fff', color: on ? '#fff' : palette.textSecondary, cursor: 'pointer' }}
                      >
                        {f}
                      </button>
                    );
                  })}
                </div>
                <span style={{ fontSize: 11, color: palette.textMuted, lineHeight: 1.5 }}>{formatNote[format]}</span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.07em', color: palette.textFaint, textTransform: 'uppercase' }}>Include sections</span>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(150px, 1fr))', gap: '4px 18px' }}>
                  {([
                    ['deal', 'Deal Summary'],
                    ['thesis', 'Investment Thesis'],
                    ['hr', 'Highlights & Risks'],
                    ['uw', 'Underwriting Summary'],
                    ['scen', 'Scenario Summary'],
                    ['dil', 'Diligence & Open Items'],
                  ] as [keyof Sections, string][]).map(([k, label]) => {
                    const on = sections[k];
                    return (
                      <div
                        key={k}
                        role="checkbox"
                        aria-checked={on}
                        tabIndex={0}
                        onClick={() => setSections((s) => ({ ...s, [k]: !s[k] }))}
                        style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 12.5, color: on ? palette.ink : palette.textMuted, cursor: 'pointer', padding: '3px 0' }}
                      >
                        <span style={{ width: 14, height: 14, borderRadius: 4, border: on ? `1px solid ${NAVY}` : '1px solid #cfcec9', background: on ? NAVY : '#fff', color: '#fff', fontSize: 9.5, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>
                          {on ? '✓' : ''}
                        </span>
                        {label}
                      </div>
                    );
                  })}
                </div>
              </div>
              {/* FON-54 §7 (Sam 09-11): Preview Memo / "✓ Preview reviewed" removed for MVP — it rendered no artifact, it only flipped a flag; when PDF/PPT generation is enabled, restore Preview Memo as an actual rendered preview. */}
            </div>
          </div>

          {/* ── Export & share ── */}
          <div style={{ ...card(), marginBottom: 16 }}>
            <div style={{ padding: '11px 16px', borderBottom: '1px solid #f2f1ec', display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
              <span style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <span style={eyebrow()}>Export &amp; share</span>
                <span style={{ fontSize: 11.5, color: palette.textMuted }}>
                  {canExport
                    ? 'Deliverables render from the latest completed Base Case model run.'
                    : 'Run the model to generate deliverables from the completed Base Case run.'}
                </span>
                {flaggedSections.length > 0 && (
                  <span data-testid="memo-export-stale-note" style={{ fontSize: 11.5, color: AMBER, fontWeight: 600 }}>
                    The narrative does not: {flaggedSections.map((k) => AI_SECTION_LABEL[k]).join(', ')} cannot be
                    shown to match this run. Regenerate before you send a deliverable out.
                  </span>
                )}
              </span>
              <span style={{ fontSize: 10.5, color: palette.textFaint }}>
                {canExport ? 'Base Case · Latest model run' : 'Awaiting model run'}
              </span>
            </div>
            <div style={{ padding: '14px 16px', display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 14, alignItems: 'start' }}>
              {/* Sam, 2026-11-27 — the IC Memo PDF and Deal Presentation PPTX
                  are self-serve: the worker endpoints (`/export/memo.pdf`,
                  `/export/presentation.pptx`) render from the latest model run
                  and carry the deal's Readiness in the footer (FON-80), so a
                  reader always sees how far the model is. */}
              {([
                { title: 'Excel Model', ext: '.xlsx', body: 'Complete underwriting model with assumptions, calculations and source references.', path: 'excel', live: true },
                { title: 'IC Memo', ext: '.pdf', body: 'Committee memo from the latest model run. The footer carries the deal\'s Readiness and extraction score.', path: 'memo.pdf', live: true },
                { title: 'Deal Presentation', ext: '.pptx', body: 'Committee deck from the latest model run, same figures and footer as the memo.', path: 'presentation.pptx', live: true },
              ] as { title: string; ext: string; body: string; path: 'excel' | 'memo.pdf' | 'presentation.pptx'; live: boolean }[]).map(({ title, ext, body, path, live }) => {
                const busy = exportBusy === path;
                return (
                <div key={title} style={{ border: '1px solid #eae9e4', borderRadius: 8, padding: '14px 15px', display: 'flex', flexDirection: 'column', gap: 7 }}>
                  <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 10 }}>
                    <span style={{ fontSize: 13, fontWeight: 600, color: palette.ink }}>{title}</span>
                    <span style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.05em', color: palette.textMuted, background: palette.ground, borderRadius: 4, padding: '2px 6px' }}>{ext}</span>
                  </div>
                  <span style={{ fontSize: 12, color: palette.textSecondary, lineHeight: 1.55, flex: 1 }}>{body}</span>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 12, paddingTop: 2 }}>
                    {live ? (
                      <button
                        type="button"
                        disabled={!canExport || exportBusy !== null}
                        onClick={() => void handleExport(path, ext)}
                        title={canExport ? `Download ${ext}` : 'Available after model run'}
                        style={{
                          fontFamily: 'inherit', fontSize: 12, fontWeight: 600, padding: '7px 14px', borderRadius: 6,
                          border: canExport ? `1px solid ${NAVY}` : '1px solid #eae9e4',
                          background: canExport ? NAVY : palette.ground,
                          color: canExport ? '#fff' : '#a8a7a2',
                          cursor: canExport && !exportBusy ? 'pointer' : 'default',
                          opacity: canExport && exportBusy && !busy ? 0.6 : 1,
                        }}
                      >
                        {busy ? 'Generating…' : canExport ? `Download ${ext}` : 'Available after model run'}
                      </button>
                    ) : null}
                  </div>
                </div>
                );
              })}
            </div>
          </div>

          {/* ── Ready for Investment Committee ── */}
          <div style={{ ...card(), border: `1px solid ${icReady ? (openCritical > 0 ? 'oklch(85% 0.07 75)' : 'oklch(80% 0.08 155)') : '#eae9e4'}` }}>
            <div style={{ padding: '12px 16px', borderBottom: '1px solid #f2f1ec', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 13.5, fontWeight: 700, color: palette.ink }}>
                {icDecided
                  ? `Committee decision: ${dealStatus}`
                  : icReady
                    ? openCritical > 0
                      ? `✓ IC Ready · ${openCritical} critical item${openCritical === 1 ? '' : 's'} unresolved`
                      : '✓ This deal is IC Ready'
                    : 'Ready for Investment Committee?'}
              </span>
              <span style={{ fontSize: 11, color: palette.textMuted }}>
                {icDecided
                  ? 'Recorded on the deal status · change it from the status menu in the deal header'
                  : icReady
                    ? `Marked IC Ready · Base Case${openCritical > 0 ? ' · unresolved items acknowledged, not resolved' : ''}`
                    : `${blockers} item${blockers === 1 ? '' : 's'} outstanding`}
              </span>
            </div>
            <div style={{ padding: '12px 16px', display: 'grid', gridTemplateColumns: '1fr auto', gap: 24, alignItems: 'center' }}>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(240px, 1fr))', gap: '4px 24px' }}>
                {checklist.map((c) => (
                  <div key={c.label} style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 12.5, color: c.ok ? palette.hoverInk : palette.ink, padding: '4px 0' }}>
                    <span style={{ width: 14, textAlign: 'center', color: c.ok ? GREEN : AMBER, fontSize: 12 }}>{c.ok ? '✓' : '⚠'}</span>
                    {c.label}
                  </div>
                ))}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 9, alignItems: 'flex-end' }}>
                {!icReady && !icDecided && openCritical > 0 && (
                  <div
                    role="checkbox"
                    aria-checked={ack}
                    tabIndex={0}
                    onClick={() => setAck((a) => !a)}
                    style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 12, color: palette.hoverInk, cursor: 'pointer', maxWidth: 300, textAlign: 'left' }}
                  >
                    <span style={{ width: 14, height: 14, borderRadius: 4, border: ack ? `1px solid ${NAVY}` : '1px solid #cfcec9', background: ack ? NAVY : '#fff', color: '#fff', fontSize: 9.5, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>
                      {ack ? '✓' : ''}
                    </span>
                    Acknowledge the unresolved critical items and proceed to committee
                  </div>
                )}
                {!icDecided && (
                <button
                  type="button"
                  disabled={statusBusy || (!icReady && !canMark)}
                  title={icReady ? 'Sets the deal status back to In Progress' : 'Sets the deal status to IC Ready'}
                  onClick={() => void toggleIcReady()}
                  style={{
                    fontFamily: 'inherit', fontSize: 12.5, fontWeight: 600, padding: '9px 18px', borderRadius: 6, border: 'none',
                    background: icReady ? '#fff' : canMark ? NAVY : '#e6e5e0',
                    color: icReady ? palette.ink : canMark ? '#fff' : '#a8a7a2',
                    cursor: statusBusy ? 'wait' : icReady || canMark ? 'pointer' : 'not-allowed', whiteSpace: 'nowrap',
                    boxShadow: icReady ? 'inset 0 0 0 1px #d8d7d2' : undefined,
                  }}
                >
                  {icReady ? 'Undo IC Ready' : 'Mark as IC Ready'}
                </button>
                )}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

// ─────────────────────────── shared chrome helpers ────────────────────────
function card(): React.CSSProperties {
  return { background: palette.cardWhite, border: `1px solid ${palette.border}`, borderRadius: 10 };
}
function eyebrow(): React.CSSProperties {
  return { fontSize: 10.5, fontWeight: 700, letterSpacing: '.06em', color: palette.eyebrow, textTransform: 'uppercase' };
}
function HeaderRow({ title, note, divider }: { title: string; note: string; divider?: boolean }) {
  return (
    <div
      style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12, flexWrap: 'wrap',
        ...(divider ? { padding: '11px 16px', borderBottom: '1px solid #f2f1ec' } : { marginBottom: 10 }),
      }}
    >
      <span style={eyebrow()}>{title}</span>
      <span style={{ fontSize: 10.5, color: palette.textFaint }}>{note}</span>
    </div>
  );
}

/**
 * One Deal-snapshot KPI tile. Identical to what it always rendered — the
 * label, the origin dot and the Base Case value — plus the Phase 2.4
 * traceability affordance: the tile is a button that walks the figure down
 * to the page it came from, and a "Trace to source" caption appears ON HOVER
 * ONLY, floated under the tile so nothing on the card reflows.
 */
function SnapshotTile({
  m,
  first,
  dealId,
}: {
  m: { label: string; value: string; state: ValueState; src: string; engine: string; path: string; sub?: string[] };
  first: boolean;
  dealId: string;
}) {
  const [hover, setHover] = useState(false);
  const trace = () =>
    openLineage({
      dealId,
      // A headline figure is a `kpi:` node; fall back to the raw engine
      // value when the graph did not promote it.
      rootId: [`kpi:${m.engine}.${m.path}`, `engine:${m.engine}.${m.path}`],
      title: m.label,
    });
  return (
    <div
      role="button"
      tabIndex={0}
      aria-label={`Trace ${m.label} to source`}
      onClick={trace}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          trace();
        }
      }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onFocus={() => setHover(true)}
      onBlur={() => setHover(false)}
      title={`${m.label} → ${m.src} · Base Case output, read-only here`}
      style={{ position: 'relative', display: 'flex', flexDirection: 'column', gap: 4, padding: '2px 14px 2px 0', borderLeft: first ? 'none' : '1px solid #f2f1ec', paddingLeft: first ? 0 : 14, cursor: hover ? 'pointer' : 'help' }}
    >
      <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.04em', color: palette.textMuted, textTransform: 'uppercase', lineHeight: 1.3 }}>
        {m.label}
      </span>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 16, fontWeight: 600, color: palette.ink, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>
        <ProvenanceDot state={m.state} size={7} />
        {m.value}
      </span>
      {m.sub?.map((line) => (
        // FON-122 — the figure behind a derived tile (the entry NOI behind the
        // cap; the T-12 NOI behind the in-place cap) and its basis, in plain sight.
        <span key={line} style={{ fontSize: 9.5, color: palette.textMuted, lineHeight: 1.3 }}>
          {line}
        </span>
      ))}
      {hover && (
        <span style={{ position: 'absolute', top: '100%', left: first ? 0 : 14, marginTop: 1, fontSize: 9, fontWeight: 600, letterSpacing: '.02em', color: LINK, whiteSpace: 'nowrap', pointerEvents: 'none' }}>
          Trace to source →
        </span>
      )}
    </div>
  );
}

// ─────────────────────────── pending (no model) ───────────────────────────
function PendingBanner({ metrics }: { metrics: DealMetrics }) {
  return (
    <>
      <div style={{ background: NAVY, borderRadius: 10, padding: '20px 24px', marginBottom: 16 }}>
        <div style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.1em', color: '#8b93a7', textTransform: 'uppercase' }}>
          Investment Committee Memo
        </div>
        <div style={{ fontSize: 23, fontWeight: 600, color: '#fff', marginTop: 5 }}>{metrics.propertyName}</div>
        <div style={{ fontSize: 12, color: '#9fb2df', marginTop: 4 }}>Model assessment · Pending model run</div>
      </div>
      <div style={{ ...card(), padding: '28px 24px', textAlign: 'center' }}>
        <h3 style={{ fontSize: 14, fontWeight: 600, color: palette.ink, margin: '0 0 6px' }}>Recommendation pending model run</h3>
        <p style={{ fontSize: 12.5, color: palette.textSecondary, maxWidth: 520, margin: '0 auto', lineHeight: 1.6 }}>
          Once the underwriting engines have run on this deal, Fondok assembles the IC recommendation — verdict, thesis,
          highlights and risks — from the live Base Case returns. Upload the financials and run the model to populate this
          workspace.
        </p>
      </div>
    </>
  );
}

// ─────────────────────────── highlights / risks list ──────────────────────
interface MemoListProps {
  title: string;
  titleColor: string;
  items: MemoPoint[];
  /** FON-54 — whether this list is provably the current run's (see `Freshness`). */
  freshness: Freshness;
  /** The draft is still missing a figure it quotes: nothing to read or edit yet. */
  reading?: boolean;
  listKey: ListKey;
  rowMenu: string | null;
  setRowMenu: (v: string | null) => void;
  rowRefs: React.MutableRefObject<Map<string, HTMLSpanElement>>;
  onMove: (list: ListKey, i: number, dir: -1 | 1) => void;
  onRemove: (list: ListKey, i: number) => void;
  onAdd: (list: ListKey) => void;
  onEditText: (list: ListKey, i: number, text: string) => void;
  onFocusRow: (key: string) => void;
  drag: { list: ListKey; index: number } | null;
  setDrag: (v: { list: ListKey; index: number } | null) => void;
  onDropAt: (list: ListKey, index: number) => void;
}

function MemoList(props: MemoListProps) {
  const { title, titleColor, items: drafted, freshness, reading, listKey, rowMenu, setRowMenu, rowRefs, onMove, onRemove, onAdd, onEditText, onFocusRow, drag, setDrag, onDropAt } = props;
  const items = reading ? [] : drafted;
  return (
    <div style={{ ...card(), display: 'flex', flexDirection: 'column' }}>
      <div style={{ padding: '11px 16px', borderBottom: '1px solid #f2f1ec', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
        <span style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          <span style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: '.06em', color: titleColor, textTransform: 'uppercase' }}>{title}</span>
          {isFlagged(freshness) && (
            <span
              data-testid={`memo-stale-${listKey}`}
              title={REASONS.stale_run.explanation}
              style={staleChip()}
            >
              {FRESHNESS_CHIP[freshness as 'stale' | 'unknown']}
            </span>
          )}
        </span>
        <span style={{ fontSize: 10.5, color: palette.textFaint }}>{reading ? '' : `${items.length} points`}</span>
      </div>
      <div style={{ padding: '4px 16px 10px', flex: 1 }}>
        {items.map((it, i) => {
          const key = `${listKey}:${i}`;
          const open = rowMenu === key;
          return (
            <div
              key={key}
              draggable
              onDragStart={(e) => { setDrag({ list: listKey, index: i }); e.dataTransfer.effectAllowed = 'move'; }}
              onDragOver={(e) => { if (drag && drag.list === listKey) e.preventDefault(); }}
              onDrop={(e) => { e.preventDefault(); onDropAt(listKey, i); }}
              onDragEnd={() => setDrag(null)}
              style={{
                display: 'flex', gap: 10, alignItems: 'flex-start', padding: '10px 6px 10px 0',
                borderBottom: '1px solid #f7f6f3', borderRadius: 6, position: 'relative',
                opacity: drag && drag.list === listKey && drag.index === i ? 0.5 : 1,
              }}
            >
              <span title="Drag to reorder" style={{ fontSize: 11, color: '#dedcd6', cursor: 'grab', paddingTop: 3, flexShrink: 0 }}>⠿</span>
              <span
                ref={(el) => {
                  if (el) rowRefs.current.set(key, el);
                  else rowRefs.current.delete(key);
                }}
                contentEditable
                suppressContentEditableWarning
                onBlur={(e) => onEditText(listKey, i, e.currentTarget.textContent?.trim() ?? '')}
                style={{ fontSize: 12.5, lineHeight: 1.6, color: palette.hoverInk, flex: 1, minWidth: 0, outline: 'none' }}
              >
                {it.t}
              </span>
              <span style={{ display: 'flex', gap: 9, alignItems: 'center', flexShrink: 0, paddingTop: 1 }}>
                {it.ai && (
                  <span title="Drafted by Fondok from the underwriting" style={{ fontSize: 9, fontWeight: 600, letterSpacing: '.04em', color: '#c3c2bd', whiteSpace: 'nowrap' }}>
                    AI drafted
                  </span>
                )}
                <span
                  role="button"
                  tabIndex={0}
                  title="More"
                  onClick={(e) => { e.stopPropagation(); setRowMenu(open ? null : key); }}
                  style={{ fontSize: 11, color: '#c3c2bd', cursor: 'pointer', lineHeight: 1 }}
                >
                  •••
                </span>
              </span>
              {open && (
                <div
                  onClick={(e) => e.stopPropagation()}
                  style={{ position: 'absolute', top: 30, right: 4, zIndex: 20, background: '#fff', border: '1px solid #e2e1dc', borderRadius: 7, boxShadow: '0 8px 20px rgba(0,0,0,.10)', padding: 4, width: 150, display: 'flex', flexDirection: 'column' }}
                >
                  <div onClick={() => onFocusRow(key)} style={menuItem()}>Edit text</div>
                  <div onClick={() => onMove(listKey, i, -1)} style={menuItem()}>Move up</div>
                  <div onClick={() => onMove(listKey, i, 1)} style={menuItem()}>Move down</div>
                  <div onClick={() => onRemove(listKey, i)} style={{ ...menuItem(), color: RED }}>Delete</div>
                </div>
              )}
            </div>
          );
        })}
        {reading ? (
          <div role="status" data-testid={`memo-reading-${listKey}`} style={{ fontSize: 12, color: palette.textSecondary, padding: '10px 0 2px' }}>
            Reading in-place occupancy and ADR…
          </div>
        ) : (
          <div role="button" tabIndex={0} onClick={() => onAdd(listKey)} style={{ fontSize: 11.5, color: LINK, fontWeight: 600, cursor: 'pointer', padding: '10px 0 2px' }}>
            + Add point
          </div>
        )}
      </div>
    </div>
  );
}
function menuItem(): React.CSSProperties {
  return { fontSize: 12, color: palette.ink, padding: '7px 9px', borderRadius: 5, cursor: 'pointer' };
}
/** Warn-toned chip on a section whose currency cannot be demonstrated. */
function staleChip(): React.CSSProperties {
  return {
    fontSize: 9.5, fontWeight: 700, letterSpacing: '.06em', color: AMBER,
    background: 'oklch(97% 0.03 75)', border: '1px solid oklch(90% 0.05 75)',
    borderRadius: 4, padding: '2px 6px', whiteSpace: 'nowrap', textTransform: 'none',
  };
}

// ─────────────────────────── scenario summary ─────────────────────────────
// Reads the same run-scoped compare endpoint as Scenario Analysis, but renders
// only the headline Base / Downside / Upside outcomes for the IC. Never
// duplicates the sensitivity experience — the memo stays anchored to Base.
interface ScenarioKpi {
  id: string;
  name: string;
  isBase: boolean;
  irr: number | null;
  em: number | null;
  noi: number | null;
  exit: number | null;
  dscr: number | null;
}

function pathNum(obj: unknown, path: (string | number)[]): number | null {
  let cur: unknown = obj;
  for (const key of path) {
    if (cur == null) return null;
    if (typeof key === 'number') {
      if (!Array.isArray(cur)) return null;
      cur = cur[key];
    } else if (typeof cur === 'object') {
      cur = (cur as Record<string, unknown>)[key];
    } else {
      return null;
    }
  }
  return typeof cur === 'number' ? cur : null;
}

/**
 * QA round 5 (Sam, 2026-12-07) — the Scenario summary card said "Loading
 * scenarios…" and never stopped on the live deal (not reproducible with a
 * fresh session, where the two reads settle in 4–5 s). The whole load is now
 * bounded: past this, the card says the scenarios could not be loaded and
 * offers Retry, and the memo checklist is told the analysis is not available.
 */
export const SCENARIO_LOAD_TIMEOUT_MS = 25_000;
export const SCENARIOS_LOAD_FAILED = 'Scenarios could not be loaded';

function ScenarioSummary({ dealId, isMock, onLoaded }: { dealId: string; isMock: boolean; onLoaded: (v: boolean) => void }) {
  const [rows, setRows] = useState<ScenarioKpi[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  // Retry re-runs the effect; nothing else about the card changes.
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (isMock || !isWorkerConnected()) { setRows([]); setLoading(false); setFailed(false); onLoaded(false); return; }
    let alive = true;
    const ac = new AbortController();
    setLoading(true);
    setFailed(false);
    // The bound on the WHOLE load (list + compare). Firing it ends the attempt:
    // the in-flight request is aborted (both reads carry the one signal), any
    // later settlement is ignored, and the card shows the failure state.
    const timer = setTimeout(() => {
      if (!alive) return;
      alive = false;
      ac.abort();
      setRows(null);
      setFailed(true);
      setLoading(false);
      onLoaded(false);
    }, SCENARIO_LOAD_TIMEOUT_MS);
    (async () => {
      try {
        const scs = await api.scenarios.list(dealId, ac.signal);
        if (!alive) return;
        const base = scs?.find((s) => s.is_base);
        const others = (scs ?? []).filter((s) => !s.is_base).slice(0, 2);
        const ids = [base?.id, ...others.map((s) => s.id)].filter((x): x is string => typeof x === 'string');
        if (ids.length === 0) { setRows([]); onLoaded(false); return; }
        const cmp = await api.scenarios.compare(dealId, ids, ac.signal);
        if (!alive) return;
        const kpis: ScenarioKpi[] = cmp.scenarios.map((c) => {
          const e = c.engines as Record<string, { outputs?: unknown }>;
          return {
            id: c.scenario_id,
            name: c.scenario_name,
            isBase: c.is_base,
            irr: pathNum(e.returns?.outputs, ['levered_irr']),
            em: pathNum(e.returns?.outputs, ['equity_multiple']),
            // FON-54 #1 / FON-59 #3 — the SAME selector ScenarioComparePanel's
            // `stab_noi` row uses: the worker's published stabilization block,
            // read off its own stabilized year. IC Memo, Scenario Analysis and
            // Overview therefore cannot print different "stabilized" numbers.
            // FON-82 — after the FF&E reserve, like every other surface.
            noi: stabilizedNoiAfterReserve(e),
            exit: pathNum(e.returns?.outputs, ['gross_sale_price']),
            dscr: pathNum(e.debt?.outputs, ['year_one_dscr']),
          };
        });
        kpis.sort((a, b) => (a.isBase === b.isBase ? 0 : a.isBase ? -1 : 1));
        setRows(kpis);
        onLoaded(kpis.length > 0);
      } catch {
        // A failed read (or the timeout's abort racing the request) is the
        // failure state with Retry — never the spinner, never an empty "No
        // saved scenarios" that would be a claim about the deal.
        if (alive) { setRows(null); setFailed(true); onLoaded(false); }
      } finally {
        clearTimeout(timer);
        if (alive) setLoading(false);
      }
    })();
    return () => { alive = false; clearTimeout(timer); ac.abort(); };
  }, [dealId, isMock, onLoaded, attempt]);

  const METRICS: { key: keyof ScenarioKpi; label: string; fmt: (n: number) => string; delta: (d: number) => string }[] = [
    { key: 'irr', label: 'Levered IRR', fmt: (n) => fmtPct(n, 1), delta: (d) => `${d >= 0 ? '+' : '−'}${Math.abs(d * 100).toFixed(1)} pts` },
    { key: 'em', label: 'Equity Multiple', fmt: (n) => `${n.toFixed(2)}x`, delta: (d) => `${d >= 0 ? '+' : '−'}${Math.abs(d).toFixed(2)}x` },
    { key: 'noi', label: STABILIZED_NOI_LABEL, fmt: (n) => mm(n), delta: (d) => `${d >= 0 ? '+' : '−'}$${(Math.abs(d) / 1e6).toFixed(2)}M` },
    { key: 'exit', label: 'Exit Value', fmt: (n) => mm(n), delta: (d) => `${d >= 0 ? '+' : '−'}$${(Math.abs(d) / 1e6).toFixed(2)}M` },
    { key: 'dscr', label: 'DSCR (Y1)', fmt: (n) => `${n.toFixed(2)}x`, delta: (d) => `${d >= 0 ? '+' : '−'}${Math.abs(d).toFixed(2)}x` },
  ];

  const base = rows?.find((r) => r.isBase) ?? rows?.[0] ?? null;
  const cols = rows ?? [];

  return (
    <div style={{ ...card(), marginBottom: 16 }}>
      <div style={{ padding: '11px 16px', borderBottom: '1px solid #f2f1ec', display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12 }}>
        <span style={eyebrow()}>Scenario summary</span>
        <Link href={`/projects/${dealId}?tab=scenarios`} style={{ fontSize: 11, color: LINK, fontWeight: 600, textDecoration: 'none' }}>View Scenario Analysis →</Link>
      </div>
      <div style={{ padding: '2px 16px 10px' }}>
        {loading ? (
          <div style={{ padding: '14px 0', fontSize: 12, color: palette.textMuted }}>Loading scenarios…</div>
        ) : failed ? (
          <div data-testid="memo-scenarios-failed" style={{ padding: '10px 0', fontSize: 12, color: palette.textSecondary, display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <span>{SCENARIOS_LOAD_FAILED}. The memo is unaffected; the scenario comparison is on the Scenario Analysis tab.</span>
            <button
              type="button"
              onClick={() => setAttempt((a) => a + 1)}
              style={{ fontSize: 11, fontWeight: 600, color: LINK, background: 'none', border: `1px solid ${palette.border}`, borderRadius: 6, padding: '3px 9px', cursor: 'pointer' }}
            >
              Retry
            </button>
          </div>
        ) : cols.length === 0 ? (
          <p style={{ fontSize: 12, color: palette.textSecondary, padding: '10px 0' }}>
            No saved scenarios yet. Build a downside / upside case in{' '}
            <Link href={`/projects/${dealId}?tab=scenarios`} style={{ color: LINK }}>Scenario Analysis</Link>{' '}to compare outcomes here.
          </p>
        ) : (
          <>
            <div style={{ display: 'grid', gridTemplateColumns: `1.4fr repeat(${cols.length}, 1fr)`, fontSize: 9.5, fontWeight: 700, letterSpacing: '.06em', color: palette.textFaint, textTransform: 'uppercase', padding: '10px 0 8px', borderBottom: '1px solid #f2f1ec' }}>
              <span>Metric</span>
              {cols.map((c) => {
                const issue = scenarioReturnsIssue(c, base);
                return (
                  <span key={c.id} style={{ textAlign: 'right', display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 2 }}>
                    <span>{c.isBase && c.name.toLowerCase() !== 'base' ? `${c.name} (Base)` : c.name}</span>
                    {issue && (
                      <span
                        data-testid={`memo-scenario-needs-rerun-${c.id}`}
                        title={SCENARIO_ISSUE_LABEL[issue]}
                        style={{ fontSize: 9, letterSpacing: '.04em', color: AMBER, textTransform: 'uppercase' }}
                      >
                        {SCENARIO_NEEDS_RERUN}
                      </span>
                    )}
                  </span>
                );
              })}
            </div>
            {METRICS.map((m) => {
              const baseVal = base ? (base[m.key] as number | null) : null;
              return (
                <div key={String(m.key)} style={{ display: 'grid', gridTemplateColumns: `1.4fr repeat(${cols.length}, 1fr)`, alignItems: 'center', padding: '9px 0', borderBottom: '1px solid #f7f6f3', fontSize: 12.5 }}>
                  <span style={{ color: '#7c8088' }}>{m.label}</span>
                  {cols.map((c) => {
                    // An IRR of exactly 0 against a non-zero Base, or a negative
                    // multiple, is the solver failing — not a result. Those two
                    // metrics render as unavailable with the reason; the other
                    // rows (NOI, exit, DSCR) are still real engine outputs.
                    const issue = m.key === 'irr' || m.key === 'em' ? scenarioReturnsIssue(c, base) : null;
                    const v = issue ? null : (c[m.key] as number | null);
                    const d = !c.isBase && v != null && baseVal != null ? v - baseVal : null;
                    const good = d != null && d >= 0;
                    return (
                      <span key={c.id} style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums', display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 1 }}>
                        <span
                          title={issue ? `${SCENARIO_ISSUE_LABEL[issue]} — re-run the scenario.` : undefined}
                          style={{ color: c.isBase ? palette.ink : palette.hoverInk, fontWeight: c.isBase ? 600 : 400 }}
                        >
                          {v == null ? '—' : m.fmt(v)}
                        </span>
                        {d != null && Math.abs(d) > 1e-9 && (
                          <span style={{ fontSize: 10.5, color: good ? GREEN : RED }}>{m.delta(d)}</span>
                        )}
                      </span>
                    );
                  })}
                </div>
              );
            })}
            <div style={{ fontSize: 10.5, color: palette.textFaint, lineHeight: 1.5, paddingTop: 9 }}>
              Saved scenarios are comparisons against Base. The memo and every export stay anchored to the Base Case.
            </div>
          </>
        )}
      </div>
    </div>
  );
}
