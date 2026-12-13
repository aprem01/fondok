'use client';
/**
 * MarketTab — canonical rebuild (FON-72).
 *
 * Rebuilt to match `design/canonical/Market Tab.dc.html` using the shared
 * design-system layer (`@/components/design`: KpiTile, SectionCard, SubTabNav,
 * StatementTable, ProvenanceDot + tokens). Three sub-tabs — Market Overview,
 * Transaction Comps, Index Analysis — each wired to live data from the market
 * API / engine outputs. NOTHING is a prototype placeholder: every value reads
 * from `api.market.*`, `getEngineField`, or is rendered as the canonical
 * "awaiting data" treatment (never a fabricated number). Provenance origin is
 * consulted from `/provenance` where a matching engine field exists and falls
 * back to the value's derived origin otherwise.
 *
 * The one canonical Data Key strip lives in `projects/[id]/page.tsx` (full
 * width, under the tab bar) — this tab renders NO per-tab legend.
 */
import { useEffect, useState, type CSSProperties, type ReactNode } from 'react';
import { useParams } from 'next/navigation';
import { useSubTab } from '@/lib/hooks/useSubTab';
import Link from 'next/link';
import { MapPinned } from 'lucide-react';
import {
  api,
  isWorkerConnected,
  type TransactionCompEntry,
  type TransactionCompsResult,
  type ValueState,
  type EngineName,
  type DealProvenanceResponse,
  type MarketCompSetBlock,
  type MarketCompSetHotel,
  type MarketTtmBlendBlock,
  type MarketGrowthBlock,
  type MarketSupplyGrowthBlock,
  type MarketPipelineHotel,
} from '@/lib/api';
import { useDeal } from '@/lib/hooks/useDeal';
import { useEngineOutputs, getEngineField } from '@/lib/hooks/useEngineOutputs';
import { useHistoricalBaseline } from '@/lib/hooks/useHistoricalBaseline';
import { useSource } from '@/lib/hooks/useDealProvenance';
import { useToplineStatus } from '@/lib/hooks/useToplineStatus';
import { isGrowthOnly } from '@/lib/topline';
import { Refused, asReasonCode, type ReasonCode } from '@/components/help/Refused';
import { Tooltip } from '@/components/help/Tooltip';
import { useToast } from '@/components/ui/Toast';
import {
  palette,
  prov,
  KpiTile,
  SectionCard,
  SubTabNav,
  ProvenanceDot,
  StatementTable,
} from '@/components/design';
import IndexAnalysisSection from './pl/IndexAnalysisSection';
import { compSetKeys, indexSeriesInputs, indexSeriesSpan, indexSeriesSpanReady, type StrTrendAPI } from './pl/indexAnalysisModel';
import { PL_SUB_LABEL, TAB_LABEL } from '@/lib/projectTabs';

// ─── worker payload shapes ──────────────────────────────────────────────────
// Real STR/CoStar market data served by /deals/{id}/market-data
// (apps/worker/app/api/documents.py _aggregate_market_data). Populated once an
// STR_TREND / CoStar report is uploaded + extracted.
interface StrCompRow {
  name: string;
  keys: number | null;
  occupancy_pct: number | null;
  adr_usd: number | null;
  revpar_usd: number | null;
  status?: 'active' | 'closed' | null;
}
// QA round 6 — the three fields the Index Analysis series span reads
// (`indexSeriesInputs`): the STR TTM period end / report month and the
// subject's annual rows. Same worker payload as the model's `StrTrendAPI`.
interface StrTrend extends Pick<StrTrendAPI, 'ttm_period_end' | 'report_month' | 'subject_annual'> {
  subject_occupancy_pct: number | null;
  subject_adr_usd: number | null;
  subject_revpar_usd: number | null;
  rgi_revpar_index: number | null;
  ari_adr_index: number | null;
  mpi_occupancy_index: number | null;
  comp_set_size: number | null;
  total_keys: number | null;
  compset: StrCompRow[];
}
interface MarketDataResp {
  deal_id: string;
  str_trend: StrTrend | null;
  sources?: Record<string, unknown>;
}
// `GET /market/{deal_id}/overview` — mirrors apps/worker/app/api/market.py
// MarketOverview. Indices are null until the STR/CoStar feed is wired up.
interface WorkerMarketOverview {
  deal_id: string;
  market: string | null;
  keys: number | null;
  brand: string | null;
  service: string | null;
  property_name: string | null;
  occupancy_index: number | null;
  adr_index: number | null;
  revpar_index: number | null;
  // FON-61 (E-009 / E-007 / E-008) — the worker's single comp-set derivation,
  // the definition of the TTM comp-set blend, and demand / supply growth read
  // off the MARKET_STUDY extractions. Absent on an older worker → the tab
  // falls back to its `/market-data` roster read (count = roster rows).
  comp_set?: MarketCompSetBlock | null;
  ttm_blend?: MarketTtmBlendBlock | null;
  /** Review 12 (nit B) — the blend could not be read (worker error), not "no TTM line". */
  ttm_blend_failed?: boolean | null;
  demand_growth?: MarketGrowthBlock | null;
  supply_growth?: MarketSupplyGrowthBlock | null;
}

/**
 * Review 12 (nit B) — the Submarket Snapshot's note when the worker reports
 * `ttm_blend_failed`: the methodology line is missing because the STR lane
 * could not be read this time, not because the report states no TTM line.
 */
export const TTM_BLEND_READ_FAILED_NOTE =
  'TTM · comp-set blend could not be read from the STR extraction (worker error) — not a missing TTM line. The blend methodology is unavailable until the read succeeds.';

// FON-59 #4 / FON-61 §3 — the sub-tab *id* is the URL slug
// (`?tab=market&sub=…`); the label is display only.
const SUB_TABS = [
  { id: 'market-overview', label: 'Market Overview' },
  { id: 'transaction-comps', label: 'Transaction Comps' },
  { id: 'index-analysis', label: 'Index Analysis' },
] as const;
type SubTab = (typeof SUB_TABS)[number]['id'];
const SUB_TAB_IDS = SUB_TABS.map((t) => t.id) as readonly SubTab[];


// ─── canonical colors (from design tokens) ──────────────────────────────────
const GREEN = prov.green; // document-sourced market metric
const GRAY = prov.gray; // calculated
const MUTED = prov.muted; // awaiting data
const AMBER = 'oklch(50% 0.14 40)'; // negative delta (canonical AMBER)

// ─── formatters (never fabricate — null → em dash) ──────────────────────────
const money0 = (v: number): string => `$${Math.round(v).toLocaleString('en-US')}`;
const pct1 = (v: number): string => `${v.toFixed(1)}%`;
// STR occupancy arrives as a 0..1 fraction (0.715) or a whole percent (71.5);
// normalize to a whole-percent number so we never render "0.7%" for a 72% hotel.
const occPct = (v: number): number => (v <= 1.5 ? v * 100 : v);

function fmtSalePrice(usd: number | null): string {
  if (usd == null) return '—';
  if (usd >= 1_000_000) return `$${(usd / 1_000_000).toFixed(1)}M`;
  if (usd >= 1_000) return `$${(usd / 1_000).toFixed(0)}K`;
  return `$${usd.toFixed(0)}`;
}
function fmtPerKey(usd: number | null): string {
  if (usd == null) return '—';
  return `$${usd.toLocaleString('en-US', { maximumFractionDigits: 0 })}`;
}
function fmtCap2(pct: number | null): string {
  if (pct == null) return '—';
  return `${pct.toFixed(2)}%`;
}
function fmtSaleDate(s: string | null): string {
  if (!s) return '—';
  const t = s.trim();
  return /^\d{4}-\d{2}-\d{2}/.test(t) ? t.slice(0, 10) : t;
}

// STR / CoStar anonymize per-property comp performance, so every competitor's
// Occ/ADR/RevPAR comes back null. But the report publishes the subject's index
// vs the comp-set aggregate — MPI (occupancy), ARI (ADR), RGI (RevPAR) — where
// each index = subject metric ÷ comp-set metric. So the blended comp-set
// performance is recoverable: comp metric = subject metric ÷ index. Indices may
// arrive as a ratio (1.098) or index points (109.8); normalize both.
type DerivedComp = { occ: number | null; adr: number | null; revpar: number | null } | null;
function deriveCompSet(t: StrTrend | null): DerivedComp {
  if (!t) return null;
  const ratio = (idx: number | null): number | null =>
    idx == null || idx <= 0 ? null : idx > 3 ? idx / 100 : idx;
  const div = (subj: number | null, idx: number | null, normalizeSubj = false): number | null => {
    const r = ratio(idx);
    if (subj == null || r == null) return null;
    return (normalizeSubj ? occPct(subj) : subj) / r;
  };
  const occ = div(t.subject_occupancy_pct, t.mpi_occupancy_index, true);
  const adr = div(t.subject_adr_usd, t.ari_adr_index);
  const revpar = div(t.subject_revpar_usd, t.rgi_revpar_index);
  if (occ == null && adr == null && revpar == null) return null;
  return { occ, adr, revpar };
}
// STR penetration index → display points (109.8). ratio (1.098) or points both ok.
const idxPoints = (idx: number | null): number | null =>
  idx == null || idx <= 0 ? null : idx > 3 ? idx : idx * 100;

// ─── FON-60 (60.1) — extracted transactions vs SELECTED comps ───────────────
//
// Sam: "Add an Include as Comp control per row. Summary cards should calculate
// from selected comps only and clearly show something like `6 of 28 selected`."
//
// An extracted transaction is not automatically a comparable — the analyst
// decides. The selection is DEAL state (the IC reviewer must see the same comp
// set the analyst built), so it rides ``field_overrides`` like the worksheet
// layout does, and like the worksheet layout it is on the worker's
// ``_OVERRIDE_NON_ENGINE_KEYS`` skip list: analyst curation never reaches
// engine input. The default is ABSENT = all selected, so no existing deal's
// Market tab changes the day this ships.
export const SELECTED_COMPS_KEY = 'market.selected_comps';
export const SELECTED_COMPS_NOTE = `Transaction comps included in the ${TAB_LABEL.market} tab summary`;

/** Stable per-row identity: the three fields that identify a sale. */
export function compKey(c: TransactionCompEntry): string {
  return [c.name ?? '', c.sale_date ?? '', c.sale_price_usd ?? ''].join('|');
}

/** The persisted selection, or ``null`` when the analyst has not curated. */
export function readSelectedComps(
  overrides: Record<string, unknown> | null | undefined,
): string[] | null {
  const raw = overrides?.[SELECTED_COMPS_KEY];
  const list = Array.isArray(raw)
    ? raw
    : raw && typeof raw === 'object' && Array.isArray((raw as { value?: unknown }).value)
      ? ((raw as { value: unknown[] }).value)
      : null;
  if (!list) return null;
  return list.filter((k): k is string => typeof k === 'string');
}

/** The worker's median, to the digit — ``apps/worker/app/api/market.py``
 *  ``_median``. The tiles recompute from the SELECTED subset, so they must
 *  agree with the worker's whole-set figure when everything is selected. */
export function medianOf(xs: number[]): number | null {
  if (xs.length === 0) return null;
  const s = [...xs].sort((a, b) => a - b);
  const n = s.length;
  return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
}

const plural = (n: number, one: string, many: string): string => (n === 1 ? one : many);

// ─── small shared bits ──────────────────────────────────────────────────────
function AwaitingPanel({ children }: { children: ReactNode }) {
  return (
    <div
      style={{
        border: '1px dashed #d9d8d2',
        borderRadius: 8,
        background: palette.surfaceTint,
        padding: '16px 18px',
        display: 'flex',
        flexDirection: 'column',
        gap: 7,
      }}
    >
      <span
        style={{
          fontSize: 10,
          fontWeight: 700,
          letterSpacing: '.05em',
          color: palette.eyebrow,
          textTransform: 'uppercase',
        }}
      >
        Awaiting data
      </span>
      <span style={{ fontSize: 12.5, color: '#3a3f47', lineHeight: 1.5 }}>{children}</span>
    </div>
  );
}

// The canonical 12-bar seasonality curve (design's bars). Rendered only when a
// monthly index series is available; otherwise the host card shows the awaiting
// state (no monthly STR feed is extracted yet — flagged gap).
function SeasonalityBars({ data }: { data: number[] }) {
  const months = ['J', 'F', 'M', 'A', 'M', 'J', 'J', 'A', 'S', 'O', 'N', 'D'];
  const max = Math.max(...data, 1);
  return (
    <div style={{ display: 'flex', alignItems: 'flex-end', gap: 4, height: 72, marginTop: 4 }}>
      {data.map((v, i) => {
        const h = (v / max) * 100;
        return (
          <div
            key={i}
            title={`Index ${v}`}
            style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4 }}
          >
            <div
              style={{
                width: '100%',
                height: `${h}%`,
                background: h > 85 ? 'oklch(55% 0.09 200)' : 'oklch(78% 0.05 200)',
                borderRadius: '2px 2px 0 0',
              }}
            />
            <span style={{ fontSize: 9, color: palette.textFaint }}>{months[i]}</span>
          </div>
        );
      })}
    </div>
  );
}

// ─── FON-61 (E-007) — what "TTM · comp-set blend" means, from the inputs ────
const MONTHS_SHORT = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** `2025-07` → `Jul 2025`; anything else is returned as-is. */
export function monthLabel(ym: string): string {
  const m = /^(\d{4})-(\d{2})$/.exec(ym);
  if (!m) return ym;
  const idx = Number(m[2]) - 1;
  return idx >= 0 && idx < 12 ? `${MONTHS_SHORT[idx]} ${m[1]}` : ym;
}

/**
 * The one-line methodology for the Market Occupancy / ADR / RevPAR tiles,
 * composed ONLY from the worker's `ttm_blend` + `comp_set` blocks (the rows,
 * the period and the hotels actually used) — never from prose defaults. Null
 * when the worker has not supplied the blend (older worker / no STR), so the
 * card shows nothing rather than a generic claim.
 */
export function ttmBlendMethodology(
  blend: MarketTtmBlendBlock | null | undefined,
  compSet: MarketCompSetBlock | null | undefined,
): string | null {
  if (!blend || (blend.occupancy_pct == null && blend.adr_usd == null && blend.revpar_usd == null)) {
    return null;
  }
  const formula =
    'Comp-set blend = subject TTM ÷ STR penetration index (Occupancy ÷ MPI, ADR ÷ ARI, RevPAR ÷ RGI)';
  const docs = blend.documents.length ? blend.documents.join(', ') : 'STR report';
  const period =
    blend.period_basis === 'subject_monthly_series' && blend.period_start && blend.period_end
      ? `${monthLabel(blend.period_start)} – ${monthLabel(blend.period_end)}${
          blend.months ? ` (${blend.months} months, subject monthly series)` : ''
        }`
      : blend.period_basis === 'report_year' && blend.report_year
        ? `trailing twelve months of the ${blend.report_year} report`
        : 'trailing twelve months as reported';
  let hotels = 'the comp set as reported';
  if (compSet && compSet.active_count != null) {
    // FON-126 — hotel-name lists join on " · ", never ", ": a roster name can
    // itself contain a comma ("Z Ocean Hotel, Classico A Sonesta Collection").
    const active = compSet.hotels.filter((h) => h.status === 'active').map((h) => h.name);
    const names = active.length ? `: ${active.join(HOTEL_NAME_SEP)}` : '';
    const keys = compSet.active_keys != null ? `; ${compSet.active_keys.toLocaleString('en-US')} keys` : '';
    const closed = compSet.closed_count
      ? `; ${compSet.closed_names.join(HOTEL_NAME_SEP)} closed — excluded`
      : '';
    hotels = `${compSet.active_count} active ${plural(compSet.active_count, 'hotel', 'hotels')}${names}${keys}${closed}`;
  }
  return (
    `${formula}. Source: ${docs}; period ${period}; comp set: ${hotels}. ` +
    "STR's comp-set figures are room-night totals across those hotels (larger hotels weigh more); " +
    'Fondok applies no weighting of its own.'
  );
}

// ─── FON-61 (E-008) — Demand / Supply Growth tiles from MARKET_STUDY ────────
const signedPct1 = (v: number): string => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(1)}%`;

type GrowthTile = { value: ReactNode; sub: string; color: string; awaiting: boolean };

/** The dash + reason for a growth tile the worker could not populate. */
function refusedTile(reason: string | null | undefined, detail: string | null | undefined): GrowthTile {
  const code = asReasonCode(reason);
  // Review 5 (important B): `listed_without_counts` means the report IS on
  // the deal and lists the projects — the sub-line must not say "awaiting".
  const sub =
    code === 'no_source'
      ? `not in the uploaded reports (${code})`
      : code === 'listed_without_counts'
        ? `listed in the report without key counts (${code})`
        : code
          ? `awaiting CoStar submarket report (${code})`
          : 'awaiting CoStar submarket report';
  return {
    value: code ? <Refused reason={code} detail={detail ?? undefined}>—</Refused> : '—',
    sub,
    color: MUTED,
    awaiting: true,
  };
}

/** "· 2026 forecast +5.0%" when the report also states a forecast — labelled, never the value. */
const forecastSuffix = (pct: number | null | undefined, label: string | null | undefined): string =>
  pct != null ? ` · ${label ?? 'forecast'} ${signedPct1(pct)}` : '';

export function demandGrowthTile(block: MarketGrowthBlock | null | undefined): GrowthTile {
  if (!block) return refusedTile(null, null);
  if (block.value_pct == null) {
    const refused = refusedTile(block.reason, block.detail);
    // A forecast is never promoted to the value; when it is all the report
    // states, the dash stays and the sub-line says what the report forecasts.
    if (block.forecast_pct != null) {
      const doc = block.forecast_input?.doc_name ?? 'market study';
      return { ...refused, sub: `no actual in the uploaded reports · ${block.forecast_label ?? 'forecast'} ${signedPct1(block.forecast_pct)} · ${doc}` };
    }
    return refused;
  }
  const doc = block.inputs[0]?.doc_name ?? 'market study';
  const basis = block.basis === 'derived_from_series' ? ' · derived from the demand series' : '';
  return {
    value: signedPct1(block.value_pct),
    sub: `${block.period_label ?? 'as reported'} · ${doc}${basis}${forecastSuffix(block.forecast_pct, block.forecast_label)}`,
    color: block.basis === 'derived_from_series' ? GRAY : GREEN,
    awaiting: false,
  };
}

/**
 * The "Under Construction" tile: pipeline rooms as a share of existing
 * inventory. It is NOT a growth rate — the report's own supply-change figure
 * is the growth figure and lives on the Supply Pipeline card as "Submarket
 * supply growth" — so the value prints without a sign and the label says
 * what it is.
 */
export function supplyGrowthTile(block: MarketSupplyGrowthBlock | null | undefined): GrowthTile {
  if (!block) return refusedTile(null, null);
  // Review 8 (nit C): the tile is the under-construction share of existing
  // inventory, so its tooltip carries only the sentences about those two —
  // never the filter note or another stage's story.
  if (block.under_construction_pct == null) {
    return refusedTile(
      block.reason,
      pickSupplyDetail(block.detail, block.pipeline_filter?.note, ['existing', 'under_construction'], asReasonCode(block.reason)),
    );
  }
  const uc = block.under_construction_rooms?.toLocaleString('en-US') ?? null;
  // Review 6 (important A): a share of inventory is never signed — "final planning 2.5%".
  const fp =
    block.final_planning_pct != null ? ` · final planning ${sharePct1(block.final_planning_pct)}` : '';
  const share = sharePct1(block.under_construction_pct);
  // The report's own "% of inventory" row vs. rooms ÷ existing inventory —
  // the sub-line says which, because the two are different claims.
  if (block.under_construction_pct_basis === 'reported') {
    const rooms = uc ? `${uc} rooms under construction · ` : '';
    return {
      value: share,
      sub: `${rooms}${block.under_construction_pct.toFixed(1)}% of inventory as reported${fp}`,
      color: GREEN,
      awaiting: false,
    };
  }
  const existing = block.existing_rooms?.toLocaleString('en-US') ?? '—';
  return {
    value: share,
    sub: `${uc ?? '—'} rooms under construction ÷ ${existing} existing${fp}`,
    color: GRAY,
    awaiting: false,
  };
}

/** "5.7%" — a share of inventory, never signed like a growth rate. */
function sharePct1(pct: number): string {
  return `${pct < 0 ? '−' : ''}${Math.abs(pct).toFixed(1)}%`;
}

/**
 * The same pipeline hotel can arrive from two sheets of one export — one
 * carrying its status, the other its opening date. Merge rows by normalised
 * name (+ keys when both state one), keeping every stated attribute, so a
 * hotel is listed once with its status AND its opening date.
 * 2026-12-13 — the status, stage and renovation note come from ONE copy (the
 * first whose printed status decides, else the first that decides, else the
 * first with a printed status), so a row never
 * shows one copy's stage beside another copy's status. The worker sums its
 * stages from the same merge (`merge_listed_projects`).
 */
export function mergePipelineHotels(hotels: MarketPipelineHotel[]): MarketPipelineHotel[] {
  const norm = (s: string | null | undefined) => (s ?? '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const groups: { name: string; keys: number | null; copies: MarketPipelineHotel[] }[] = [];
  for (const h of hotels) {
    const name = norm(h.name);
    const g = name
      ? groups.find((o) => o.name === name && (o.keys == null || h.keys == null || o.keys === h.keys))
      : undefined;
    if (!g) {
      groups.push({ name, keys: h.keys ?? null, copies: [h] });
      continue;
    }
    g.copies.push(h);
    g.keys = g.keys ?? h.keys ?? null;
  }
  return groups.map(({ keys, copies }) => {
    const first = copies[0];
    if (copies.length === 1) return { ...first };
    // Same order as the worker: a printed status that decides, then any copy
    // that decides (a list's default stage), then a printed status.
    const decided = (c: MarketPipelineHotel) => c.bucket != null || !!c.filed_under || !!c.renovation_noted;
    const lead =
      copies.find((c) => c.status?.trim() && decided(c)) ??
      copies.find(decided) ??
      copies.find((c) => c.status?.trim()) ??
      first;
    const firstOf = <T,>(pick: (c: MarketPipelineHotel) => T | null | undefined): T | null =>
      copies.map(pick).find((v) => v != null) ?? null;
    return {
      ...first,
      keys,
      status: lead.status ?? firstOf((c) => c.status),
      bucket: lead.bucket ?? null,
      renovation_noted: lead.renovation_noted || null,
      filed_under: lead.filed_under ?? null,
      expected_open: copies.find((c) => c.expected_open?.trim())?.expected_open ?? first.expected_open ?? null,
      market: firstOf((c) => c.market),
      submarket: firstOf((c) => c.submarket),
      doc_name: firstOf((c) => c.doc_name),
      doc_id: firstOf((c) => c.doc_id),
      page: firstOf((c) => c.page),
    };
  });
}

/**
 * The worker's pipeline-filter note as a reader sees it: sentence case, and
 * without the row-count diagnostics it puts in parentheses (FON-126: the
 * worker may append a sentence after them, so they are not only at the end).
 */
export function plainPipelineNote(note: string): string {
  const stripped = note.replace(/\s*\([^()]*rows? carry no market[^()]*\)/i, '').trim();
  return stripped ? stripped.charAt(0).toUpperCase() + stripped.slice(1) : stripped;
}

/**
 * Review 7 (nit D) — the worker's supply detail minus the pipeline-filter
 * note. The note has its own line on the card, and it embeds document names
 * and market terms ("St. Louis Pipeline Export.xlsx", "Under Construction
 * Export.xlsx") that must never be read as a sentence about a pipeline row.
 */
export function stripPipelineFilterNote(detail: string | null | undefined, note: string | null | undefined): string {
  const d = detail?.trim() ?? '';
  const n = note?.trim();
  if (!d || !n) return d;
  return d.split(n).join(' ').replace(/\s{2,}/g, ' ').trim();
}

/**
 * QA round 6 — the worker's renovation-exclusion sentence ("5 listed renovation
 * projects (1,137 rooms) are existing inventory and are not counted as new
 * supply.") is rendered by the card's own footnote; remove it from the footer.
 */
// Review pass 4 (F24): the worker appends " (N read from the same sentence as a
// named renovation project)" before the period when any sibling was inferred
// (the live b67bfdee shape); the clause is part of the sentence and is stripped
// with it — the card's own footnote carries the disclosure instead.
export const RENOVATION_SENTENCE_RE =
  /\d[\d,]* listed renovation projects? ?(?:\([^)]*\))? (?:is|are) existing inventory and (?:is|are) not counted as new supply(?: \(\d+ read from the same sentence as a named renovation project\))?\.?/g;

export function stripRenovationSentence(detail: string): string {
  return detail.replace(RENOVATION_SENTENCE_RE, ' ').replace(/\s{2,}/g, ' ').trim();
}

/**
 * Review 7 (nit D) — the worker-authored detail as sentences. A boundary is a
 * period followed by whitespace, except after one of the place / title
 * abbreviations in `SENTENCE_ABBREVIATIONS` ("St. Louis", "Ft. Lauderdale",
 * "Mt. Pleasant", "Dr.", "Jr.", "Sr.", "No. 5"). Review 8 (nit B): an explicit
 * allow-list, not a length rule — "Co.", "Inc.", "Fla." end a sentence like
 * any other word, so two worker sentences are never merged. " — " is never a
 * boundary: the worker's own sentences carry one mid-sentence ("… listed
 * without key counts (…) — no room total can be summed for them."). No regex
 * lookbehind (review-7 important A). Review 11 (important B): a period inside
 * straight double quotes is never a boundary — the worker quotes document
 * names ("CoStar Pipeline Rev. 2 Planned & UC.xlsx").
 */
export const SENTENCE_ABBREVIATIONS = ['St', 'Ft', 'Mt', 'Dr', 'Jr', 'Sr', 'No'] as const;
const ABBREVIATION_BEFORE_PERIOD = new RegExp(`(^|[\\s(])(${SENTENCE_ABBREVIATIONS.join('|')})$`);
/**
 * Review 12 (important A): `index` is inside a quoted span only when an
 * opening `"` before it is CLOSED by a `"` after it. Quotes pair up left to
 * right (open, close, open, close …) and the parity resets at every close, so
 * a stray quote inside a name ('CoStar 12" Submarket Report.xlsx', an older
 * worker) or an unclosed one can never swallow every later sentence.
 */
export function insideQuotes(text: string, index: number): boolean {
  let open = -1;
  for (let i = 0; i < text.length; i += 1) {
    if (text.charCodeAt(i) !== 34) continue; // "
    if (open < 0) {
      if (i > index) return false; // every quote before `index` is closed
      open = i;
    } else {
      if (open < index && index < i) return true;
      open = -1;
    }
  }
  return false; // an unclosed quote quotes nothing
}
export function splitDetailSentences(detail: string | null | undefined): string[] {
  const text = detail?.trim() ?? '';
  if (!text) return [];
  const out: string[] = [];
  const boundary = /\.\s+/g;
  let start = 0;
  let m: RegExpExecArray | null;
  while ((m = boundary.exec(text)) !== null) {
    if (insideQuotes(text, m.index)) continue;
    const before = text.slice(start, m.index);
    if (ABBREVIATION_BEFORE_PERIOD.test(before)) continue;
    out.push(text.slice(start, m.index + 1));
    start = m.index + m[0].length;
  }
  const rest = text.slice(start).trim();
  if (rest) out.push(rest);
  return out;
}

/** The Supply Pipeline rows a worker detail sentence can be about. */
export type SupplyRowKey = 'existing' | 'under_construction' | 'final_planning' | 'planned' | 'supply_change';

// Review 6 (nit B + pre-existing D): the worker's detail is one or more
// sentences, each about a named row ("Under-construction projects are listed
// without key counts …", "existing submarket inventory not in the uploaded
// reports.", "Planned projects are listed …"). A tooltip carries only the
// sentence(s) that name its row(s) — never the under-construction story on
// the inventory or Planned dash; a row no sentence names gets the ontology
// text alone. The pipeline-filter note names no row.
const ROW_SENTENCE: Record<SupplyRowKey, RegExp | null> = {
  existing: /^submarket inventory:|existing submarket inventory/i,
  under_construction: /under.construction|^supply pipeline not in/i,
  final_planning: /final.planning/i,
  planned: /\bplanned\b/i,
  supply_change: null,
};

// Review 10 (nit F): a sentence that LEADS with a row's stable key belongs to
// that row alone — the words after the key (a document name such as "CoStar
// Planned & Under Construction Pipeline.xlsx") never route it to another row.
// The worker writes the inventory sentence this way ("Submarket inventory:
// stated as 0 in <document> — treated as not stated.").
// Review 13 (nit E): the stage keys match the worker's `STAGE_ROW_KEY`
// ("Under construction:", "Final planning:", "Planned:") — the stated-0 →
// summed sentence ("Planned: the report states 0 rooms; the listed projects
// were summed instead.") is keyed this way and lands on the VALUED row's
// tooltip (`pickKeyedSupplyDetail`). The hyphenated spellings are accepted
// too. The unsummable stage sentences still route by their words.
const ROW_KEY: Record<SupplyRowKey, RegExp | null> = {
  existing: /^submarket inventory:/i,
  under_construction: /^under[\s-]construction:/i,
  final_planning: /^final[\s-]planning:/i,
  planned: /^planned:/i,
  supply_change: null,
};

/** The row a detail sentence is keyed to, or null when it has no leading key. */
export function supplySentenceKey(sentence: string): SupplyRowKey | null {
  const s = sentence.trimStart();
  for (const key of Object.keys(ROW_KEY) as SupplyRowKey[]) {
    const re = ROW_KEY[key];
    if (re && re.test(s)) return key;
  }
  return null;
}

// Review 11 (important B): the openers of the worker's supply sentences
// (market_study_reader.read_supply_growth). A fragment that starts with one of
// these — or with a row key — begins a new sentence; anything else that
// follows a keyed sentence is a piece of it (an older worker's unquoted
// document name split at ". ") and is glued back on. Review pass 6 (F38): the
// stage-unread sentence ("Stage not read for N listed project(s) (…): …") is
// one too — a pass-5 worker emitted it LAST, right after the keyed "Planned:
// …" sentence, and it rode into the Planned tooltip and printed twice.
// Review pass 18: so are the refused-figure sentence ("Not read as a stage
// total: "planned on hold rooms" (300); …") and the renovation-noted one
// ("Renovation noted beside the stage for N listed project(s) (…): …").
// 2026-12-13: and the filed-under, listed-more-than-once and foreign-export
// sentences ("Filed under "on hold" …", "Listed more than once …", "Figures
// stated in "X.xlsx" …").
const WORKER_SENTENCE_OPENER =
  /^((under.construction|final.planning|planned) projects are listed\b|supply pipeline not in\b|existing submarket inventory\b|under-construction rooms\b|stage not read\b|not read as a stage total\b|renovation noted beside the stage\b|filed under\b|listed more than once\b|figures stated in\b)/i;
const FOOTER_ONLY_OPENER = /^(filed under\b|listed more than once\b|figures stated in\b)/i;
export function isWorkerSentenceOpener(fragment: string): boolean {
  return WORKER_SENTENCE_OPENER.test(fragment.trimStart());
}

/**
 * Review 11 (important B): once a sentence is keyed, the fragments after it
 * are absorbed into it until one starts with a row key or a known worker
 * sentence opener — so a keyed sentence split inside a document name still
 * reaches its row whole, and never lands a tail on another row.
 */
export function mergeKeyedFragments(sentences: readonly string[]): string[] {
  const out: string[] = [];
  let open: string | null = null;
  for (const s of sentences) {
    const keyed = supplySentenceKey(s) != null;
    if (open != null && !keyed && !isWorkerSentenceOpener(s)) {
      open = `${open} ${s.trim()}`;
      continue;
    }
    if (open != null) out.push(open);
    open = keyed ? s : null;
    if (!keyed) out.push(s);
  }
  if (open != null) out.push(open);
  return out;
}

/**
 * The worker detail sentences about the given rows, in the worker's order;
 * `undefined` when none names them. The pipeline-filter note is removed first
 * (review-7 nit D). A `no_document` detail is about every row and passes
 * through whole (review-7 nit F). Shared by the Supply Pipeline dashes and the
 * Supply Growth tile (review-8 nit C).
 */
export function pickSupplyDetail(
  detail: string | null | undefined,
  note: string | null | undefined,
  rows: readonly SupplyRowKey[],
  code: ReasonCode | null,
): string | undefined {
  if (code === 'no_document') return detail?.trim() || undefined;
  const sentences = mergeKeyedFragments(splitDetailSentences(stripPipelineFilterNote(detail, note)));
  const regexes = rows.map((r) => ROW_SENTENCE[r]).filter((re): re is RegExp => re != null);
  const picked = sentences.filter((s) => {
    const keyed = supplySentenceKey(s);
    if (keyed) return rows.includes(keyed); // keyed sentence: the key decides, the words do not
    // 2026-12-13: these are about listed projects or a document, never a stage
    // row — their quoted labels and file names may carry stage words.
    if (FOOTER_ONLY_OPENER.test(s.trimStart())) return false;
    return regexes.some((re) => re.test(s));
  });
  return picked.length ? picked.join(' ') : undefined;
}

/**
 * Review 13 (nit E): the worker's KEYED sentences about one row — and only
 * those (a valued row never borrows a sentence by its words). The Supply
 * Pipeline shows them on the row's value as a tooltip; the footer prints the
 * whole detail as before.
 */
export function pickKeyedSupplyDetail(
  detail: string | null | undefined,
  note: string | null | undefined,
  key: SupplyRowKey,
): string | undefined {
  const sentences = mergeKeyedFragments(splitDetailSentences(stripPipelineFilterNote(detail, note)));
  const picked = sentences.filter((s) => supplySentenceKey(s) === key);
  return picked.length ? picked.join(' ') : undefined;
}

/** FON-126 — separator for lists of hotel names (a name can contain a comma). */
export const HOTEL_NAME_SEP = ' · ';

/**
 * FON-126 — whether the Under construction / Final planning / Planned room
 * totals are the report's own stated figures or the listed projects summed
 * by status, from the worker's `*_rooms_basis`. Null when the worker sends
 * no basis (older worker) or no total is shown, so nothing is claimed.
 */
/**
 * FON-126 (Sam QA 2026-11-27, deal b67bfdee) — the Pipeline Hotel table
 * showed the extraction's raw status values ("under_construction",
 * "planned") while the summary rows above it said "Under construction" /
 * "Final planning" / "Planned / unentitled", so five "planned" projects
 * appeared to sit under a "Final planning 1,300" row that is the report's
 * own stated Final Planning total (CoStar p.3: 1,300 rooms / 7 projects),
 * not a sum of those five. The buckets are unchanged — the report's Final
 * Planning figure and its list's "planned" projects are different stage
 * counts and do not add up — but the three stage names are now one map,
 * used by the summary rows and the table alike, and the status as listed
 * in the document is kept on the row as a tooltip.
 */
/**
 * QA round 5 (Sam, 2026-12-07) — the pipeline hotel table's four columns
 * (Pipeline hotel · Keys · Status · Opens). The old template reserved 434px of
 * fixed minimum (`minmax(160px,2fr) 60px minmax(110px,1fr) minmax(80px,1fr)` +
 * gaps) inside a card that can be ~364px wide in the `auto-fit, minmax(400px)`
 * section grid, so the Opens column was clipped. The name column keeps an 80px
 * floor (it ellipsizes; it may not collapse to nothing when the content-sized
 * Keys / Opens columns are wide), the status column may shrink to zero and
 * wraps, and Keys / Opens take only their text (Opens wraps too), so the table
 * fits its card at every width with every column still readable.
 */
export const PIPELINE_TABLE_COLUMNS = 'minmax(80px,2fr) auto minmax(0,1fr) auto';

export const PIPELINE_BUCKET_LABEL: Record<NonNullable<MarketPipelineHotel['bucket']>, string> = {
  under_construction: 'Under construction',
  final_planning: 'Final planning',
  planned: 'Planned',
};

/** Review pass 19 — an extractor enum value (`under_construction`), not
 *  wording a document prints. */
const EXTRACTOR_STATUS_ENUM = /^[a-z]+(_[a-z]+)+$|^(planned|renovation)$/;

/** The stage shown in the table: the bucket's label; with no bucket, the
 *  status exactly as the document lists it (never an invented stage). A row
 *  counted in no stage whose status is an extractor enum value (a
 *  renovation-noted "under_construction" cell) reads "Not counted" — the enum
 *  would read as the very stage it was left out of; the tooltip keeps it. */
export function pipelineBucketLabel(
  bucket: MarketPipelineHotel['bucket'],
  status: string | null | undefined,
  renovationNoted?: boolean | null,
  filedUnder?: string | null,
): string {
  if (bucket) return PIPELINE_BUCKET_LABEL[bucket];
  const raw = status?.trim();
  // 2026-12-13: filed under a hold / shelved group by the report.
  if (filedUnder?.trim()) return 'Not counted';
  // Review pass 20: the worker's flag decides for a renovation-noted row,
  // whatever its status wording ("Under Construction" printed as a stage).
  if (renovationNoted) return 'Not counted';
  if (raw && EXTRACTOR_STATUS_ENUM.test(raw)) return 'Not counted';
  return raw || '—';
}

/** Tooltip: the raw status when it is not already the label. */
export function pipelineStatusTooltip(
  bucket: MarketPipelineHotel['bucket'],
  status: string | null | undefined,
  renovationNoted?: boolean | null,
  filedUnder?: string | null,
): string | undefined {
  const raw = status?.trim();
  if (!bucket && filedUnder?.trim()) {
    return `${raw ? `Status as listed: ${raw}. ` : ''}Filed under "${filedUnder.trim()}" in the report, so it is counted in no stage.`;
  }
  if (!bucket && renovationNoted) {
    return `${raw ? `Status as listed: ${raw}. ` : ''}A renovation is noted beside its stage, so it is counted in no stage.`;
  }
  if (!raw) return undefined;
  const label = pipelineBucketLabel(bucket, status);
  return raw === label ? undefined : `Status as listed: ${raw}`;
}

export function pipelineRoomsBasisNote(supply: MarketSupplyGrowthBlock | null | undefined): string | null {
  if (!supply) return null;
  const parts: { label: string; basis: 'reported' | 'summed' }[] = [];
  if (supply.under_construction_rooms != null && supply.under_construction_rooms_basis) {
    parts.push({ label: 'under construction', basis: supply.under_construction_rooms_basis });
  }
  if (supply.final_planning_rooms != null && supply.final_planning_rooms_basis) {
    parts.push({ label: 'final planning', basis: supply.final_planning_rooms_basis });
  }
  if (supply.planned_rooms != null && supply.planned_rooms_basis) {
    parts.push({ label: 'planned', basis: supply.planned_rooms_basis });
  }
  if (!parts.length) return null;
  const reported = parts.filter((p) => p.basis === 'reported').map((p) => p.label);
  const summed = parts.filter((p) => p.basis === 'summed').map((p) => p.label);
  const clauses: string[] = [];
  if (reported.length) {
    clauses.push(
      `${reported.join(' and ')} ${reported.length === 1 ? 'is' : 'are'} the report’s own stated ${
        reported.length === 1 ? 'total' : 'totals'
      }, not a sum of the listed projects`,
    );
  }
  if (summed.length) {
    clauses.push(`${summed.join(' and ')} ${summed.length === 1 ? 'is' : 'are'} the sum of the listed projects by status`);
  }
  const text = `${clauses.join('; ')}.`;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// ─── §1 Submarket Snapshot ──────────────────────────────────────────────────
export function SubmarketSnapshot({
  derivedComp,
  compSet,
  rosterCount,
  compKeyCount,
  blend,
  blendFailed = false,
  demand,
  supply,
  submarketLabel,
}: {
  derivedComp: DerivedComp;
  /** FON-61 (E-009) — the worker's ONE comp-set derivation (count AND keys
   *  over the active hotels). Null on an older worker. */
  compSet: MarketCompSetBlock | null;
  /** Fallback hotel count when the worker block is absent: the number of
   *  roster rows the keys are summed over — never the report's rollup, which
   *  counts closed hotels the keys exclude. */
  rosterCount: number | null;
  compKeyCount: number | null;
  blend: MarketTtmBlendBlock | null;
  /** Review 12 (nit B) — the worker's `ttm_blend_failed`; shows the read-failed note in place of the methodology. */
  blendFailed?: boolean;
  demand: MarketGrowthBlock | null;
  supply: MarketSupplyGrowthBlock | null;
  submarketLabel: string | null;
}) {
  const hotelCount = compSet?.active_count ?? rosterCount;
  const keyCount = compSet?.active_keys ?? compKeyCount;
  const inventory =
    hotelCount && keyCount
      ? `${hotelCount} ${plural(hotelCount, 'hotel', 'hotels')}`
      : keyCount
        ? `${keyCount.toLocaleString()} keys`
        : '—';
  const closedNote = compSet?.closed_count
    ? ` · ${compSet.closed_count} closed excluded`
    : '';
  const invSub = keyCount ? `${keyCount.toLocaleString()} keys in comp set${closedNote}` : 'competitive set';
  const demandTile = demandGrowthTile(demand);
  const supplyTile = supplyGrowthTile(supply);
  const tiles: { label: string; value: ReactNode; sub: string; color: string; awaiting?: boolean }[] = [
    { label: 'Inventory', value: inventory, sub: invSub, color: GREEN },
    {
      label: 'Market Occupancy',
      value: derivedComp?.occ != null ? pct1(derivedComp.occ) : '—',
      sub: derivedComp?.occ != null ? 'TTM · comp-set blend' : 'awaiting STR report',
      color: derivedComp?.occ != null ? GREEN : MUTED,
      awaiting: derivedComp?.occ == null,
    },
    {
      label: 'Market ADR',
      value: derivedComp?.adr != null ? money0(derivedComp.adr) : '—',
      sub: derivedComp?.adr != null ? 'TTM · comp-set blend' : 'awaiting STR report',
      color: derivedComp?.adr != null ? GREEN : MUTED,
      awaiting: derivedComp?.adr == null,
    },
    {
      label: 'Market RevPAR',
      value: derivedComp?.revpar != null ? money0(derivedComp.revpar) : '—',
      sub: derivedComp?.revpar != null ? 'Occupancy × ADR' : 'awaiting STR report',
      color: derivedComp?.revpar != null ? GRAY : MUTED,
      awaiting: derivedComp?.revpar == null,
    },
    { label: 'Demand Growth', ...demandTile },
    { label: 'Under Construction', ...supplyTile },
  ];
  const context = submarketLabel
    ? `${submarketLabel} · competitive-set aggregate`
    : "Subject's local competitive set";
  const methodology = ttmBlendMethodology(blend, compSet);
  return (
    <SectionCard title="Submarket Snapshot" note={context}>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit,minmax(158px,1fr))',
          gap: 10,
          marginTop: 12,
        }}
      >
        {tiles.map((t) => (
          <KpiTile
            key={t.label}
            label={t.label}
            value={t.value}
            sub={t.sub}
            valueColor={t.color}
            style={t.awaiting ? { background: palette.surfaceTint } : undefined}
          />
        ))}
      </div>
      {methodology && (
        <div
          data-testid="ttm-blend-methodology"
          style={{ fontSize: 11, color: palette.textMuted, marginTop: 10, lineHeight: 1.5 }}
        >
          {methodology}
        </div>
      )}
      {!methodology && blendFailed && (
        // Review 12 (nit B): a failed blend READ is not "no TTM line" — say so where the methodology would be.
        <div
          data-testid="ttm-blend-read-failed"
          role="note"
          style={{ fontSize: 11, color: palette.textMuted, marginTop: 10, lineHeight: 1.5 }}
        >
          {TTM_BLEND_READ_FAILED_NOTE}
        </div>
      )}
    </SectionCard>
  );
}

// ─── §2 Historical Market Performance ───────────────────────────────────────
// Multi-year submarket history needs an STR Trend Report (36-month). Only the
// trailing-twelve-month blend is extracted today, so the table renders a single
// real TTM column (from the recovered comp set) — never fabricated year columns.
function HistoricalMarketPerf({ derivedComp, ttmLabel }: { derivedComp: DerivedComp; ttmLabel: string }) {
  const has = derivedComp && (derivedComp.occ != null || derivedComp.adr != null);
  return (
    <SectionCard variant="title" title="Historical Market Performance" note="STR · comp-set blend">
      {has && derivedComp ? (
        <StatementTable
          lineItemHeader="METRIC"
          columns={[ttmLabel]}
          showDots={false}
          gridTemplateColumns="minmax(150px,1.4fr) minmax(110px,1fr)"
          rows={[
            {
              label: 'Market Occupancy',
              cells: [{ text: derivedComp.occ != null ? pct1(derivedComp.occ) : '—', color: derivedComp.occ != null ? GREEN : MUTED }],
            },
            {
              label: 'Market ADR',
              cells: [{ text: derivedComp.adr != null ? money0(derivedComp.adr) : '—', color: derivedComp.adr != null ? GREEN : MUTED }],
            },
            {
              label: 'Market RevPAR',
              cells: [{ text: derivedComp.revpar != null ? money0(derivedComp.revpar) : '—', color: derivedComp.revpar != null ? GRAY : MUTED }],
            },
            { label: 'RevPAR Growth', cells: [{ text: '—', color: MUTED }] },
          ]}
          footnote="Multi-year submarket Occupancy / ADR / RevPAR history populates from an STR Trend Report (36-month). Prior-year columns stay blank until it is in the Data Room."
        />
      ) : (
        <div style={{ padding: '16px 18px' }}>
          <AwaitingPanel>
            Multi-year submarket Occupancy / ADR / RevPAR trends populate from an <b>STR Trend Report
            (36-month)</b> for this deal&apos;s comp set.
          </AwaitingPanel>
        </div>
      )}
    </SectionCard>
  );
}

// ─── §3 Monthly / TTM Performance ───────────────────────────────────────────
// Monthly movement + the 12-bar seasonality curve need a monthly STR Trend
// Report, which is not extracted yet — so this renders the canonical awaiting
// state. `SeasonalityBars` is wired for when a monthly index series lands.
function MonthlyTtmCard({ seasonality }: { seasonality: number[] | null }) {
  return (
    <SectionCard variant="title" title="Monthly / TTM Performance" note="STR Trend Report" bodyStyle={{ padding: '16px 18px' }}>
      {seasonality && seasonality.length === 12 ? (
        <SeasonalityBars data={seasonality} />
      ) : (
        <AwaitingPanel>
          Monthly movement and the 12-month seasonality curve populate from an <b>STR Trend Report
          (36-month, monthly)</b>. Only the trailing-twelve-month blend (shown in Subject vs. Comp Set
          below) is available today.
        </AwaitingPanel>
      )}
    </SectionCard>
  );
}

// ─── FON-61 (E-009) — the comp-set roster, closed hotels marked + excluded ──
/**
 * Renders the worker's roster (`comp_set.hotels`) when present — each hotel
 * with its status; a closed one carries a "closed · excluded" chip and its
 * reported keys struck through, because the count and the keys above are
 * both over the ACTIVE hotels. "Closed" is never inferred here: it is the
 * worker's explicit marker (extracted status field or STR's own "Closed - "
 * roster label), and the worker's note says which. On an older worker
 * (`hotels` null) the `/market-data` rows render as before, all active.
 * Per-property Occ / ADR / RevPAR still come from the `/market-data` rows
 * (STR anonymizes them, so they are usually "—").
 */
export function CompSetRoster({
  hotels,
  perf,
  note,
}: {
  hotels: MarketCompSetHotel[] | null;
  perf: StrCompRow[];
  note: string | null;
}) {
  type Row = {
    key: string;
    name: string;
    /** Other roster names the worker merged into this hotel ("The Betsy Hotel"). */
    aliases: string[];
    keys: number | null;
    closed: boolean;
    closedDoc: string | null;
    perf: StrCompRow | undefined;
  };
  // The worker's roster is a UNION across STR reports; the `/market-data`
  // perf rows come from one. Match on the name with STR's "Closed - " label
  // stripped and case / whitespace normalised (the worker's own union key).
  const norm = (s: string): string =>
    s.replace(/^\s*closed\s*[-–—:]\s*/i, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const rows: Row[] = hotels
    ? hotels.map((h) => {
        const aliases = h.merged_names ?? [];
        const names = [h.name, ...aliases].map(norm);
        return {
          key: `${h.index}-${h.name_as_reported}`,
          name: h.name,
          aliases,
          keys: h.keys ?? null,
          closed: h.status === 'closed',
          closedDoc: h.status_doc_name ?? null,
          perf: perf.find((p) => names.includes(norm(p.name))),
        };
      })
    : perf.map((p, i) => ({
        key: `${p.name}-${i}`,
        name: p.name,
        aliases: [],
        keys: p.keys,
        closed: false,
        closedDoc: null,
        perf: p,
      }));
  if (rows.length === 0) return null;
  const anonymized = rows.every(
    (r) => !r.perf || (r.perf.occupancy_pct == null && r.perf.adr_usd == null && r.perf.revpar_usd == null),
  );
  const compGrid = 'minmax(200px,2fr) 68px repeat(3,minmax(72px,1fr))';
  const chip: CSSProperties = {
    marginLeft: 8,
    fontSize: 9.5,
    fontWeight: 700,
    letterSpacing: '.05em',
    textTransform: 'uppercase',
    color: AMBER,
    border: `1px solid ${AMBER}`,
    borderRadius: 4,
    padding: '1px 5px',
    verticalAlign: 'middle',
  };
  return (
    <div data-testid="comp-set-roster">
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: compGrid,
          fontSize: 10,
          fontWeight: 700,
          letterSpacing: '.05em',
          color: palette.textFaint,
          textTransform: 'uppercase',
          paddingBottom: 6,
          borderBottom: `1px solid ${palette.border}`,
        }}
      >
        <span>Competitive set hotel</span>
        <span style={{ textAlign: 'right' }}>Keys</span>
        <span style={{ textAlign: 'right' }}>Occ</span>
        <span style={{ textAlign: 'right' }}>ADR</span>
        <span style={{ textAlign: 'right' }}>RevPAR</span>
      </div>
      {rows.map((r) => (
        <div
          key={r.key}
          data-testid={r.closed ? 'comp-set-hotel-closed' : 'comp-set-hotel'}
          style={{
            display: 'grid',
            gridTemplateColumns: compGrid,
            fontSize: 12.5,
            padding: '6px 0',
            borderBottom: `1px solid ${palette.hairlineRow}`,
            alignItems: 'center',
            opacity: r.closed ? 0.65 : 1,
          }}
        >
          <span style={{ color: palette.ink, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {r.name}
            {r.aliases.length > 0 && (
              <span
                data-testid="comp-set-alias"
                title={`Listed as ${r.aliases.join(HOTEL_NAME_SEP)} in another STR report — the same hotel, counted once`}
                style={{ color: palette.textFaint, marginLeft: 6, fontSize: 10.5 }}
              >
                also listed as {r.aliases.join(HOTEL_NAME_SEP)}
              </span>
            )}
            {r.closed && (
              <span
                data-testid="comp-set-closed-chip"
                style={chip}
                title={`Closed per ${r.closedDoc ?? 'the STR report'} — excluded from the comp-set count and keys`}
              >
                closed · excluded
              </span>
            )}
          </span>
          <span style={{ textAlign: 'right', color: '#3a3f47', fontVariantNumeric: 'tabular-nums' }}>
            {r.keys == null ? '—' : r.closed ? <s title="Excluded from the comp-set keys">{r.keys}</s> : r.keys}
          </span>
          <span style={{ textAlign: 'right', color: r.perf?.occupancy_pct != null ? '#3a3f47' : palette.textFaint }}>
            {r.perf?.occupancy_pct != null ? pct1(occPct(r.perf.occupancy_pct)) : '—'}
          </span>
          <span style={{ textAlign: 'right', color: r.perf?.adr_usd != null ? '#3a3f47' : palette.textFaint }}>
            {r.perf?.adr_usd != null ? money0(r.perf.adr_usd) : '—'}
          </span>
          <span style={{ textAlign: 'right', color: r.perf?.revpar_usd != null ? '#3a3f47' : palette.textFaint }}>
            {r.perf?.revpar_usd != null ? money0(r.perf.revpar_usd) : '—'}
          </span>
        </div>
      ))}
      {note && (
        <div data-testid="comp-set-note" style={{ fontSize: 11, color: palette.textMuted, marginTop: 8, lineHeight: 1.45 }}>
          {note}
        </div>
      )}
      {anonymized && (
        <div style={{ fontSize: 11, color: palette.textMuted, marginTop: 8, lineHeight: 1.45 }}>
          STR does not publish per-property Occupancy, ADR or RevPAR for the comp set — only the blended
          figures above. Individual rows show key counts only.
        </div>
      )}
    </div>
  );
}

// ─── §4 Subject vs. Comp Set ────────────────────────────────────────────────
function SubjectVsCompSet({
  strTrend,
  derivedComp,
  compSet,
  activeCount,
  compKeyCount,
  baseYearOccPct,
  baseYearAdr,
  toplineLabel,
  growthOnly = false,
  dealId,
  subjectState,
}: {
  strTrend: StrTrend;
  derivedComp: DerivedComp;
  /** FON-61 (E-009) — the worker's comp-set block (roster with statuses). */
  compSet: MarketCompSetBlock | null;
  /** Hotels counted in the comp set — the same set the keys are summed over. */
  activeCount: number | null;
  compKeyCount: number | null;
  /** FON-61 (61.1) — the Base Year Financials → Projections ACTUALLY shows
   *  (revenue engine ``years[0]``, falling back to the resolved assumption).
   *  Null until the model has run: the card then claims no Base Year rather
   *  than printing the comp set's number in its place. */
  baseYearOccPct: number | null;
  baseYearAdr: number | null;
  /** FON-116 — the benchmark the topline resolved (`topline_status.benchmark_label`),
   *  or null on an older worker / before the payload lands. */
  toplineLabel: string | null;
  /** FON-116 staged rollout — the worker runs the growth-only topline (no benchmark in use). */
  growthOnly?: boolean;
  dealId: string;
  subjectState: ValueState;
}) {
  const subjOcc = strTrend.subject_occupancy_pct != null ? occPct(strTrend.subject_occupancy_pct) : null;
  const subjAdr = strTrend.subject_adr_usd;
  const subjRevpar =
    strTrend.subject_revpar_usd != null
      ? strTrend.subject_revpar_usd
      : subjOcc != null && subjAdr != null
        ? (subjOcc / 100) * subjAdr
        : null;

  // Subject-vs-comp delta annotations.
  const delta = (subj: number | null, comp: number | null): number | null =>
    subj != null && comp != null ? subj - comp : null;
  const occDelta = delta(subjOcc, derivedComp?.occ ?? null);
  const adrDelta = delta(subjAdr, derivedComp?.adr ?? null);
  const revparDelta = delta(subjRevpar, derivedComp?.revpar ?? null);
  const deltaColor = (d: number | null): string => (d == null ? MUTED : d >= 0 ? GREEN : AMBER);
  const ptsText = (d: number | null): string =>
    d == null ? 'no comp set' : `${d >= 0 ? '+' : '−'}${Math.abs(d).toFixed(1)} pts vs. comp set`;
  const dollarText = (d: number | null): string =>
    d == null ? 'no comp set' : `${d >= 0 ? '+' : '−'}$${Math.abs(d).toFixed(0)} vs. comp set`;

  const subjectMetrics = [
    { label: 'Occupancy', value: subjOcc != null ? pct1(subjOcc) : '—', delta: ptsText(occDelta), dc: deltaColor(occDelta) },
    { label: 'ADR', value: subjAdr != null ? `$${subjAdr.toFixed(2)}` : '—', delta: dollarText(adrDelta), dc: deltaColor(adrDelta) },
    { label: 'RevPAR', value: subjRevpar != null ? `$${subjRevpar.toFixed(2)}` : '—', delta: dollarText(revparDelta), dc: deltaColor(revparDelta) },
  ];
  const blended = [
    { label: 'Keys', value: compKeyCount != null ? compKeyCount.toLocaleString() : '—' },
    { label: 'Occupancy', value: derivedComp?.occ != null ? pct1(derivedComp.occ) : '—' },
    { label: 'ADR', value: derivedComp?.adr != null ? money0(derivedComp.adr) : '—' },
    { label: 'RevPAR', value: derivedComp?.revpar != null ? money0(derivedComp.revpar) : '—' },
  ];

  const strOcc = derivedComp?.occ != null ? pct1(derivedComp.occ) : '—';
  const strAdr = derivedComp?.adr != null ? money0(derivedComp.adr) : '—';

  // ── FON-61 (61.1) — two different things, said separately ───────────────
  //
  // Sam: "Market Overview currently says the model is using 65.2% Occupancy /
  // $383 ADR as Year-1 assumptions. However, Financials → Projections actually
  // shows Base Year 71.6% / $288."
  //
  // Both numbers were right; the SENTENCE was wrong. The card was printing the
  // comp-set blend (``derivedComp``, the same object behind the blended card
  // above) and asserting it was the underwriting input. It is not: the worker
  // deliberately seeds Year-1 from the SUBJECT's own STR trailing twelve months
  // — using the forward forecast's Month-12 point instead could land far below
  // the subject's actual and tank the deal (engine_runner.py, the −19% IRR
  // foot-gun comment). So the card now names a BASIS rather than a rate, and
  // states the comp-set benchmark and the model's Base Year as two separate
  // facts, each from its own source.
  const benchmarkClause = (
    <>
      Comp-set benchmark: <b>{strOcc}</b> Occ · <b>{strAdr}</b> ADR.
    </>
  );
  const hasBaseYear = baseYearOccPct != null || baseYearAdr != null;
  const baseYearClause = hasBaseYear ? (
    <>
      P&L → Future P&L Base Year:{' '}
      <b>{baseYearOccPct != null ? pct1(baseYearOccPct) : '—'}</b> Occ ·{' '}
      <b>{baseYearAdr != null ? money0(baseYearAdr) : '—'}</b> ADR.
    </>
  ) : (
    <>The Base Year in P&L → Future P&L is not available until the model has run.</>
  );
  // FON-61 (E-009) — the caption counts the SAME hotels the keys are summed
  // over (active roster), never the report's rollup.
  const contextNote = `Trailing 12 months · STR${
    activeCount ? ` · ${activeCount}-property comp set` : ''
  }${compKeyCount ? ` · ${compKeyCount.toLocaleString()} keys` : ''}`;

  const secBtn: CSSProperties = {
    background: '#fff',
    border: '1px solid #e2e1dc',
    color: '#3a3f47',
    borderRadius: 5,
    padding: '6px 12px',
    fontSize: 11.5,
    fontWeight: 600,
    cursor: 'pointer',
    fontFamily: 'inherit',
  };
  return (
    <SectionCard title="Subject vs. Comp Set" note={contextNote}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, marginTop: 12 }}>
        {/* Subject property + blended benchmark */}
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(300px,1fr))', gap: 12 }}>
          <div style={{ border: '1px solid #dbe3f5', background: 'oklch(97.5% 0.015 250)', borderRadius: 9, padding: '13px 15px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 9 }}>
              <ProvenanceDot state={subjectState} size={8} />
              <span style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.05em', color: '#2f4a8c', textTransform: 'uppercase' }}>
                Subject property
              </span>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,1fr)', gap: 10 }}>
              {subjectMetrics.map((m) => (
                <div key={m.label}>
                  <div style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.04em', color: palette.eyebrow, textTransform: 'uppercase', marginBottom: 4 }}>
                    {m.label}
                  </div>
                  <div style={{ fontSize: 20, fontWeight: 700, color: palette.ink, fontVariantNumeric: 'tabular-nums' }}>{m.value}</div>
                  <div style={{ fontSize: 10.5, color: m.dc, marginTop: 3 }}>{m.delta}</div>
                </div>
              ))}
            </div>
          </div>
          <div style={{ border: `1px solid ${palette.border}`, borderRadius: 9, padding: '13px 15px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 9 }}>
              <ProvenanceDot state="calculated" size={8} />
              <span style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.05em', color: palette.eyebrow, textTransform: 'uppercase' }}>
                Blended competitive set — benchmark
              </span>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4,1fr)', gap: 10 }}>
              {blended.map((m) => (
                <div key={m.label}>
                  <div style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.04em', color: palette.eyebrow, textTransform: 'uppercase', marginBottom: 4 }}>
                    {m.label}
                  </div>
                  <div style={{ fontSize: 17, fontWeight: 700, color: GREEN, fontVariantNumeric: 'tabular-nums' }}>{m.value}</div>
                </div>
              ))}
            </div>
            <div style={{ fontSize: 11, color: palette.textMuted, marginTop: 9, lineHeight: 1.45 }}>
              The blended comp set is the benchmark every index on this page is measured against — recovered
              from the STR penetration indices (MPI · ARI · RGI) against the subject shown at left.
            </div>
          </div>
        </div>

        {/* Comp-set roster (per-property perf anonymized by STR); closed
            hotels marked and excluded (FON-61 E-009). */}
        <CompSetRoster hotels={compSet?.hotels ?? null} perf={strTrend.compset ?? []} note={compSet?.note ?? null} />

        {/* FON-116 / FON-117 — the retired "Use STR rates in the model"
            switch is gone: the comp set IS the model's benchmark by default
            (benchmark × penetration × ramp, plan §4.2). The card states that,
            the benchmark the topline resolved, and the Base Year the model
            shows, and links to the Topline assumptions where the level,
            penetration and ramp are set. */}
        <div
          data-testid="str-card-benchmark"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 14,
            flexWrap: 'wrap',
            background: palette.surfaceTint,
            border: `1px solid ${palette.border}`,
            borderRadius: 8,
            padding: '10px 14px',
          }}
        >
          <span style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.05em', color: palette.eyebrow, textTransform: 'uppercase' }}>
            Model benchmark
          </span>
          <span style={{ fontSize: 12.5, color: palette.ink }}>
            {growthOnly ? (
              <span data-testid="str-card-growth-only">
                The model&apos;s Year 1 is the subject&apos;s own rates (T-12 or your values), grown by the market
                growth by year — the comp set is shown here for reference; the benchmark × penetration method is not
                switched on in this workspace.{' '}
              </span>
            ) : (
              <>
                The comp set is the model&apos;s benchmark by default.{' '}
                {toplineLabel ? <>In use: <b>{toplineLabel}</b>. </> : null}
              </>
            )}
            {benchmarkClause} {baseYearClause}
          </span>
          <span style={{ display: 'flex', gap: 8, marginLeft: 'auto', alignItems: 'center' }}>
            <Link href={`/projects/${dealId}?tab=pl&sub=projections`} style={{ textDecoration: 'none' }}>
              <span style={secBtn}>Topline assumptions in {PL_SUB_LABEL.projections} →</span>
            </Link>
          </span>
        </div>
      </div>
    </SectionCard>
  );
}

// ─── §5 Index Summary ───────────────────────────────────────────────────────
function IndexSummary({ strTrend, onOpenIndex, state, seriesSpan }: {
  strTrend: StrTrend;
  onOpenIndex: () => void;
  state: ValueState;
  /** QA round 6 — the Index Analysis series span ("2019–2030"), computed from the
   *  same inputs as that tab's subtitle (`indexSeriesSpan`); null while the
   *  inputs are loading or when there is nothing to span → no years are printed. */
  seriesSpan: string | null;
}) {
  const items = [
    { key: 'MPI', label: 'Occupancy Index / MPI', v: idxPoints(strTrend.mpi_occupancy_index) },
    { key: 'ARI', label: 'ADR Index / ARI', v: idxPoints(strTrend.ari_adr_index) },
    { key: 'RGI', label: 'RevPAR Index / RGI', v: idxPoints(strTrend.rgi_revpar_index) },
  ];
  if (!items.some((i) => i.v != null)) return null;
  const note = (
    <span onClick={onOpenIndex} style={{ color: palette.linkBlue, fontWeight: 600, cursor: 'pointer' }}>
      {seriesSpan ? `Full ${seriesSpan} series in Index Analysis →` : 'Full series in Index Analysis →'}
    </span>
  );
  return (
    <SectionCard title="Index Summary" note={note}>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(210px,1fr))', gap: 12, marginTop: 12 }}>
        {items.map((it) => {
          const over = it.v != null && it.v >= 100;
          const color = it.v == null ? MUTED : over ? GREEN : AMBER;
          const width = it.v != null ? Math.min(100, it.v / 2) : 0;
          return (
            <div key={it.key} style={{ border: `1px solid ${palette.border}`, borderRadius: 8, padding: '12px 14px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8, marginBottom: 8 }}>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 10, fontWeight: 700, letterSpacing: '.04em', color: palette.eyebrow, textTransform: 'uppercase' }}>
                  <ProvenanceDot state={state} size={7} /> {it.label}
                </span>
                <span style={{ fontSize: 19, fontWeight: 700, color, fontVariantNumeric: 'tabular-nums' }}>
                  {it.v != null ? it.v.toFixed(1) : '—'}
                </span>
              </div>
              <div style={{ position: 'relative', height: 6, background: '#f0efeb', borderRadius: 3, overflow: 'hidden' }}>
                <div style={{ position: 'absolute', left: 0, top: 0, height: '100%', width: `${width}%`, background: color, borderRadius: 3 }} />
                <div style={{ position: 'absolute', left: '50%', top: 0, height: '100%', width: 1, background: '#c9c8c2' }} />
              </div>
              <div style={{ fontSize: 11, color: palette.textSecondary, marginTop: 7 }}>
                {it.v == null
                  ? 'not published'
                  : over
                    ? `Subject leads by ${(it.v - 100).toFixed(1)} points`
                    : `Subject trails by ${(100 - it.v).toFixed(1)} points`}
              </div>
            </div>
          );
        })}
      </div>
      <div style={{ fontSize: 11, color: palette.textMuted, marginTop: 10 }}>
        100 = at par with the comp set · &gt;100 = subject outperforms
      </div>
    </SectionCard>
  );
}

// ─── §6 Supply Pipeline ─────────────────────────────────────────────────────
// FON-61 (E-008) — the submarket rows read the worker's `supply_growth` block
// (MARKET_STUDY extraction): inventory, under construction and final planning
// (each as rooms and as a share of inventory), planned, and the report's own
// supply change. A row the reports do not carry shows the dash with the
// worker's reason; "Expected deliveries" is not extracted and stays awaiting.
export function SupplyPipeline({
  compKeyCount,
  supply,
}: {
  compKeyCount: number | null;
  supply: MarketSupplyGrowthBlock | null;
}) {
  const tileReason = asReasonCode(supply?.reason);
  // Review 5 (important C): each dashed row carries its OWN reason from the
  // worker (`*_reason`). The tile's `reason` is about the under-construction
  // share; `listed_without_counts` there is a statement about one stage, so
  // it is never read onto the other rows. An older worker sends no per-row
  // codes (undefined) and never that code, so its rows keep the tile's.
  const legacyRowReason = tileReason === 'listed_without_counts' ? null : tileReason;
  // Review 8 (nit D): a per-row code this build's vocabulary does not know (a
  // newer worker) falls back to the tile's reason — the row still explains
  // itself and still carries its detail — rather than a mute dash. Null / ''
  // from the worker means "this row has a figure or no reason": no tooltip.
  // Review 9 (nit D): when the tile's reason is the stage-specific
  // `listed_without_counts` (never read onto another row) the fallback is the
  // generic `no_source`, so the worker's sentence for that row still reaches
  // the user — an unknown code is never a mute dash.
  const rowReason = (own: string | null | undefined): ReasonCode | null => {
    if (own === undefined) return legacyRowReason;
    if (own == null || own === '') return null;
    return asReasonCode(own) ?? legacyRowReason ?? 'no_source';
  };
  // Review 6 (nit B + pre-existing D), review 7 (A, D, F), review 8 (C): each
  // dash carries the worker sentence(s) about ITS row — `pickSupplyDetail`,
  // shared with the Supply Growth tile.
  const dash = (own: string | null | undefined, key: SupplyRowKey): ReactNode => {
    const code = rowReason(own);
    if (!code) return '—';
    return <Refused reason={code} detail={pickSupplyDetail(supply?.detail, supply?.pipeline_filter?.note, [key], code)}>—</Refused>;
  };
  const rooms = (
    n: number | null | undefined,
    pct?: number | null,
    suffix = '',
    basis?: 'reported' | 'computed' | null,
  ): string | null => {
    // Review 5 (pre-existing E): a share of inventory is never signed — "(5.7%)", not "(+5.7%)".
    if (n != null) return `${n.toLocaleString('en-US')} rooms${pct != null ? ` (${sharePct1(pct)})` : ''}${suffix}`;
    // QA round 5 (review 4, pre-existing D) — a stated share with no room
    // count: the tile prints "X% of inventory as reported", so the row prints
    // the share alone rather than a bare dash the tile contradicts.
    if (pct != null) return `— rooms · ${sharePct1(pct)} of inventory${basis === 'reported' ? ', as reported' : ''}`;
    return null;
  };
  // Review 13 (nit E): a VALUED row whose worker sentence is keyed to it (the
  // stated-0 → summed override: "Planned: the report states 0 rooms; the listed
  // projects were summed instead.") shows that sentence on hover of the value.
  const keyedNote = (key: SupplyRowKey): string | undefined =>
    pickKeyedSupplyDetail(supply?.detail, supply?.pipeline_filter?.note, key);
  // Review 14 (nit G): the sentence says the LIST was summed, so it rides only
  // on a row whose rooms are the summed list — never on a reported total
  // (a stated 1,326 beside "the listed projects were summed instead" would
  // contradict itself).
  const valued = (text: string, key: SupplyRowKey, basis?: 'reported' | 'summed' | null): ReactNode => {
    if (basis !== 'summed') return text;
    const note = keyedNote(key);
    if (!note) return text;
    return (
      <Tooltip content={note}>
        <span
          data-testid={`pipeline-row-note-${key}`}
          data-row-note={key}
          aria-label={note}
          style={{ cursor: 'help', borderBottom: '1px dotted currentColor' }}
        >
          {text}
        </span>
      </Tooltip>
    );
  };
  const row = (
    label: string,
    text: string | null,
    color: string = GREEN,
    own?: string | null,
    key: SupplyRowKey = 'under_construction',
    basis?: 'reported' | 'summed' | null,
  ) => ({
    label,
    value: text ? valued(text, key, basis) : dash(own, key),
    color: text ? color : MUTED,
    weight: 400,
    awaiting: !text,
  });
  const reported =
    supply?.reported_supply_change_pct != null
      ? `${signedPct1(supply.reported_supply_change_pct)}${
          supply.reported_supply_change_period ? ` · ${supply.reported_supply_change_period}` : ''
        }${forecastSuffix(supply.forecast_supply_change_pct, supply.forecast_supply_change_period)}`
      : null;
  // A share stated by the report ("5.7% of inventory") renders GREEN
  // (document-sourced); one Fondok computed from rooms ÷ inventory renders
  // GRAY (calculated) — the Data Key distinction.
  const shareColor = (basis: 'reported' | 'computed' | null | undefined): string =>
    basis === 'reported' ? GREEN : GRAY;
  const rows: { label: string; value: ReactNode; color: string; weight: number; awaiting?: boolean }[] = [
    {
      label: 'Existing comp set supply',
      value: compKeyCount != null ? `${compKeyCount.toLocaleString()} keys` : '—',
      color: compKeyCount != null ? GREEN : MUTED,
      weight: 400,
      awaiting: compKeyCount == null,
    },
    // Review 9 (pre-existing C): a submarket inventory is never 0 — the worker
    // now sends null + `no_source` + a detail for a stated 0; an older worker's
    // 0 is read the same way here, never printed as "0 rooms".
    row(
      'Submarket inventory',
      supply?.existing_rooms === 0
        ? null
        : rooms(supply?.existing_rooms, null, supply?.existing_period_label ? ` · ${supply.existing_period_label}` : ''),
      GREEN,
      supply?.existing_rooms === 0 ? (supply.existing_reason ?? 'no_source') : supply?.existing_reason,
      'existing',
    ),
    // FON-126 (Sam QA 2026-11-27) — the summary rows and the project list
    // use the same three stage names (`PIPELINE_BUCKET_LABEL`), so a project
    // labelled "Planned" can never sit under a row called something else.
    row(
      PIPELINE_BUCKET_LABEL.under_construction,
      rooms(supply?.under_construction_rooms, supply?.under_construction_pct, '', supply?.under_construction_pct_basis),
      shareColor(supply?.under_construction_pct_basis),
      supply?.under_construction_reason,
      'under_construction',
      supply?.under_construction_rooms_basis,
    ),
    row(
      PIPELINE_BUCKET_LABEL.final_planning,
      rooms(supply?.final_planning_rooms, supply?.final_planning_pct, '', supply?.final_planning_pct_basis),
      shareColor(supply?.final_planning_pct_basis),
      supply?.final_planning_reason,
      'final_planning',
      supply?.final_planning_rooms_basis,
    ),
    row(PIPELINE_BUCKET_LABEL.planned, rooms(supply?.planned_rooms), GREEN, supply?.planned_reason, 'planned', supply?.planned_rooms_basis),
    { label: 'Expected deliveries', value: '—', color: MUTED, weight: 400, awaiting: true },
    row('Submarket supply growth', reported, GREEN, supply?.supply_change_reason, 'supply_change'),
  ];
  const sourceDoc = supply?.inputs.find((i) => i.doc_name)?.doc_name ?? null;
  const anyReported =
    supply?.under_construction_pct_basis === 'reported' || supply?.final_planning_pct_basis === 'reported';
  const anyComputed =
    supply?.under_construction_pct_basis === 'computed' || supply?.final_planning_pct_basis === 'computed';
  const shareNote = anyReported && anyComputed
    ? 'Shares: the report’s own "% of inventory" where it states one, otherwise rooms ÷ existing submarket inventory.'
    : anyReported
      ? 'Shares are the report’s own "% of inventory" figures (no inventory room count is stated).'
      : 'Pipeline shares = rooms ÷ existing submarket inventory.';
  const hotels = mergePipelineHotels(supply?.pipeline_hotels ?? []);
  const filter = supply?.pipeline_filter ?? null;
  // FON-126 (Sam QA 2026-11-23) — say where the listed projects come from
  // (their own documents, never inferred) and whether the room totals above
  // are the report's stated figures or a sum of the list, so the table and
  // the filter note under it cannot be read as contradicting each other.
  const listedDocs = Array.from(new Set(hotels.map((h) => h.doc_name).filter((d): d is string => !!d)));
  const roomsBasisNote = pipelineRoomsBasisNote(supply);
  const listedCaption =
    hotels.length > 0
      ? `${hotels.length} ${plural(hotels.length, 'project', 'projects')} listed${
          listedDocs.length ? ` in ${listedDocs.join(' and ')}` : ''
        }.${roomsBasisNote ? ` ${roomsBasisNote}` : ''}`
      : null;
  // QA round 5 (review 3, important B) — the worker's detail ("Planned
  // projects are listed without key counts (the report states 0 rooms for
  // the stage) — …") reaches the screen even when a source document is named
  // and no row carries a reason (the live shape: Under construction reported,
  // Planned unsummable → bare "—"): it joins the footer whenever it is sent.
  // The pipeline-filter note has its own line under the table, so that
  // sentence is not repeated here.
  // Review 7 (important C): the note leaves the footer only because the filter
  // line prints it — `showFilterLine` is true whenever a note exists, so the
  // note is on the card exactly once, table or no table.
  // Review 8 (pre-existing E): the table (and its four-column header) renders
  // only when something is LISTED; an export whose rows all failed the market
  // filter is the no-match note alone, not a header over zero rows.
  const showHotels = hotels.length > 0;
  const showFilterLine = filter != null && (showHotels || filter.total > 0 || !!filter.note?.trim());
  // QA round 6 — the worker leads `detail` with its renovation-exclusion
  // sentence; the card prints that fact once, as the footnote below, so the
  // footer drops the sentence rather than saying it twice.
  const footerDetail =
    stripRenovationSentence(showFilterLine ? stripPipelineFilterNote(supply?.detail, filter?.note) : supply?.detail?.trim() ?? '') || null;
  const footer =
    [sourceDoc ? `${shareNote} Source: ${sourceDoc}.` : null, footerDetail].filter(Boolean).join(' ') ||
    'Submarket inventory and pipeline populate from a CoStar submarket report (Market Study).';
  // QA round 6 (Sam, 2026-12-11, deal b67bfdee) — the CoStar list named five
  // "planned" hotels whose evidence was the sentence "Other high-profile
  // renovation projects include the 193-room Delano South Beach …": existing
  // inventory closed for renovation, which the stated-0 → summed rule turned
  // into "Planned 1,137 rooms". The worker now keeps such projects out of every
  // stage row (`renovation_hotels`); this footnote says so from the API's own
  // count and listed keys, and is omitted when the list is empty.
  const renovations = supply?.renovation_hotels ?? [];
  const renovationRooms =
    supply?.renovation_rooms_listed ?? renovations.reduce((acc, h) => acc + (h.keys ?? 0), 0);
  // Review pass 4 (F24) — the worker marks each renovation row `basis`
  // "stated" (its own evidence says renovation) or "inferred" (read from the
  // same sentence as a named renovation project); the footnote discloses the
  // inferred count exactly as the worker's sentence does, so stripping that
  // sentence from the footer loses nothing.
  const renovationInferred = renovations.filter((h) => h.basis === 'inferred').length;
  const renovationNote =
    renovations.length > 0
      ? `${renovations.length} listed renovation ${plural(renovations.length, 'project', 'projects')}${
          renovationRooms > 0 ? ` (${renovationRooms.toLocaleString('en-US')} rooms)` : ''
        } ${renovations.length === 1 ? 'is' : 'are'} existing inventory, not new supply${
          renovationInferred > 0
            ? ` (${renovationInferred} read from the same sentence as a named renovation project)`
            : ''
        }`
      : null;
  return (
    <SectionCard title="Supply Pipeline" note="CoStar Hospitality">
      <div style={{ marginTop: 10 }}>
        {rows.map((r) => (
          <div
            key={r.label}
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              gap: 12,
              fontSize: 12.5,
              padding: '6px 0',
              borderBottom: `1px solid ${palette.hairlineRow}`,
            }}
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: palette.textSecondary }}>
              {r.awaiting && <ProvenanceDot state="awaiting_data" size={7} />}
              {r.label}
            </span>
            <span style={{ color: r.color, fontWeight: r.weight, fontVariantNumeric: 'tabular-nums' }}>{r.value}</span>
          </div>
        ))}
      </div>
      {renovationNote && (
        <div
          data-testid="pipeline-renovation-note"
          style={{ fontSize: 11, color: palette.textMuted, marginTop: 6, lineHeight: 1.45 }}
        >
          {renovationNote}
        </div>
      )}
      <div data-testid="pipeline-footer" style={{ fontSize: 11, color: palette.textMuted, marginTop: 8, lineHeight: 1.45 }}>
        {footer}
      </div>
      {/* FON-61 (E-008) — the pipeline projects IN the deal's market. A
          multi-market export is filtered to the deal's market / submarket
          before anything is listed or summed; the filter line says how many
          of its rows matched, or that none did. */}
      {showHotels && (
        <div data-testid="pipeline-hotels" style={{ marginTop: 10 }}>
          {listedCaption && (
            <div
              data-testid="pipeline-listed"
              style={{ fontSize: 11, color: palette.textMuted, marginBottom: 6, lineHeight: 1.45 }}
            >
              {listedCaption}
            </div>
          )}
          {/* Review 9 (important A): ONE grid holds the header cells and every
              row's cells (`display: contents` wrappers keep the header / row
              test ids and keys). Separate grids per row let the `auto` tracks
              size to each row's own text, so Keys / Status / Opens zig-zagged
              row to row and against the header. */}
          {/* Review 10 (nit D): no column gap — each cell draws its own hairline, and
              a gap between cells would dash it; the 8px spacing is paddingRight on
              every cell but the last. */}
          <div
            data-testid="pipeline-hotel-table"
            style={{ display: 'grid', gridTemplateColumns: PIPELINE_TABLE_COLUMNS, alignItems: 'center' }}
          >
            <div data-testid="pipeline-hotel-header" style={{ display: 'contents' }}>
              {(['Pipeline hotel', 'Keys', 'Status', 'Opens'] as const).map((h, i) => (
                <span
                  key={h}
                  style={{
                    minWidth: 0,
                    fontSize: 10,
                    fontWeight: 700,
                    letterSpacing: '.05em',
                    color: palette.textFaint,
                    textTransform: 'uppercase',
                    paddingBottom: 6,
                    paddingRight: i === 3 ? 0 : 8,
                    borderBottom: `1px solid ${palette.border}`,
                    textAlign: i === 1 ? 'right' : undefined,
                    alignSelf: 'end',
                  }}
                >
                  {h}
                </span>
              ))}
            </div>
          {hotels.map((h, i) => {
            // Every cell is a flex box centred on the row's cross axis (so a wrapped
            // Status never leaves its neighbours sitting at the top), with the 8px
            // column spacing as paddingRight on all but the last (review 10, D + E).
            const cell = { minWidth: 0, padding: '5px 8px 5px 0', borderBottom: `1px solid ${palette.hairlineRow}`, fontSize: 12, alignSelf: 'stretch' as const, display: 'flex' as const, alignItems: 'center' as const };
            const lastCell = { ...cell, padding: '5px 0' };
            return (
            <div key={`${h.doc_id ?? ''}-${h.name ?? i}-${i}`} data-testid="pipeline-hotel" style={{ display: 'contents' }}>
              <span style={{ ...cell, color: palette.ink }}>
                {/* Review 10 (nit E): the ellipsis lives on an inner span so the cell itself stays flex-centred. */}
                <span data-testid="pipeline-hotel-name" style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {h.name ?? '—'}
                  {h.submarket && (
                    <span style={{ color: palette.textFaint, marginLeft: 6, fontSize: 10.5 }}>{h.submarket}</span>
                  )}
                </span>
              </span>
              <span style={{ ...cell, justifyContent: 'flex-end', textAlign: 'right', color: '#3a3f47', fontVariantNumeric: 'tabular-nums' }}>{h.keys ?? '—'}</span>
              <span
                style={{ ...cell, color: '#3a3f47', overflowWrap: 'anywhere' }}
                data-testid="pipeline-hotel-status"
                title={pipelineStatusTooltip(h.bucket, h.status, h.renovation_noted, h.filed_under)}
              >
                {pipelineBucketLabel(h.bucket, h.status, h.renovation_noted, h.filed_under)}
              </span>
              <span style={{ ...lastCell, color: h.expected_open ? '#3a3f47' : palette.textFaint, overflowWrap: 'anywhere' }}>{h.expected_open ?? '—'}</span>
            </div>
            );
          })}
          </div>
        </div>
      )}
      {/* Review 7 (important C): the filter line is a sibling of the table, not
          a child — a filter built from other-market rows alone has total 0 and
          no listed hotel, so inside the table block its note vanished from the
          card. It renders whenever the table does, or whenever a note exists. */}
      {filter && showFilterLine && (
        <div data-testid="pipeline-filter" style={{ fontSize: 11, color: palette.textMuted, marginTop: 6, lineHeight: 1.45 }}>
          {filter.note
            ? plainPipelineNote(filter.note)
            : `${filter.matched} of ${filter.total} rows in ${filter.doc_name ?? 'the pipeline export'} are in ${
                filter.terms.length ? filter.terms.join(' / ') : 'the deal market'
              }; the rest were not counted.`}
        </div>
      )}
    </SectionCard>
  );
}

// ─── §7 Demand Drivers ──────────────────────────────────────────────────────
function DemandDrivers() {
  return (
    <SectionCard title="Demand Drivers" note="CoStar Submarket Report" bodyStyle={{ minHeight: 0 }}>
      <div style={{ marginTop: 10 }}>
        <AwaitingPanel>
          Demand segmentation — transient / group / contract mix and demand growth by source — populates
          from a <b>CoStar Submarket Report</b>.
        </AwaitingPanel>
      </div>
    </SectionCard>
  );
}

// ─── Transaction Comps sub-tab ──────────────────────────────────────────────
type SortKey = 'Sale date' | '$ / Key' | 'Cap rate';

function TransactionCompsSection({
  workerComps,
  dealId,
  entryPerKey,
  entryCapPct,
  exitCapPct,
  storedSelection,
  onPersistSelection,
}: {
  workerComps: TransactionCompsResult | null;
  dealId: string;
  entryPerKey: number | null;
  entryCapPct: number | null;
  exitCapPct: number | null;
  /** FON-60 (60.1) — the persisted comp selection, or ``null`` when the
   *  analyst has not curated this deal (the default: everything counts). */
  storedSelection: string[] | null;
  onPersistSelection: (keys: string[]) => Promise<void>;
}) {
  const [sort, setSort] = useState<SortKey>('Sale date');
  const [showAll, setShowAll] = useState(false);
  // Local intent wins until the PATCH round-trips through the deal row, so a
  // click lands immediately. ``undefined`` = untouched this session.
  const [draftSelection, setDraftSelection] = useState<string[] | undefined>(undefined);
  const [savingSelection, setSavingSelection] = useState(false);

  if (!workerComps) {
    return (
      <SectionCard variant="title" title="Transaction Comparables">
        <div style={{ fontSize: 12, color: palette.textMuted, padding: '32px 18px', textAlign: 'center' }}>
          Loading transaction comps…
        </div>
      </SectionCard>
    );
  }
  const comps = workerComps.comps;
  if (comps.length === 0) {
    return (
      <SectionCard variant="title" title="Transaction Comparables">
        <div style={{ fontSize: 12, color: palette.textMuted, padding: '32px 18px', textAlign: 'center' }}>
          {workerComps.note ??
            'No comparable sales extracted yet. Upload an OM with a Comparable Sales table to populate this view.'}
        </div>
      </SectionCard>
    );
  }

  // ── FON-60 (60.1) — the summary is computed on the SELECTED comps ───────
  const allKeys = comps.map(compKey);
  const persisted = draftSelection ?? storedSelection;
  // An analyst has curated this deal only once a selection exists. Absent →
  // everything counts, which is exactly today's behaviour for every deal that
  // ships before this change.
  const curated = persisted != null;
  const knownKeys = new Set(allKeys);
  const selectedKeys = new Set(
    persisted == null ? allKeys : persisted.filter((k) => knownKeys.has(k)),
  );
  const selectedComps = comps.filter((c) => selectedKeys.has(compKey(c)));
  const selectedCount = selectedComps.length;
  const isSubset = selectedCount !== comps.length;

  const toggleComp = async (key: string) => {
    const next = new Set(selectedKeys);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    const ordered = allKeys.filter((k) => next.has(k));
    setDraftSelection(ordered);
    setSavingSelection(true);
    try {
      await onPersistSelection(ordered);
    } finally {
      setSavingSelection(false);
    }
  };

  const perKeys = selectedComps
    .map((c) => c.price_per_key_usd)
    .filter((v): v is number => v != null);
  const caps = selectedComps
    .map((c) => c.cap_rate_pct)
    .filter((v): v is number => v != null);
  // Same median convention as apps/worker/app/api/market.py, so an uncurated
  // deal's tile is the worker's whole-set figure to the digit.
  const median = medianOf(perKeys);
  const medianCap = medianOf(caps);
  // The worker's number over EVERY extracted transaction, kept so a curated
  // deal can still see what it started from.
  const allExtractedMedian = workerComps.median_price_per_key;
  const allExtractedCap = workerComps.median_cap_rate_pct;
  const subsetNote = `Computed on the ${selectedCount} selected ${plural(selectedCount, 'comp', 'comps')} of ${comps.length} extracted.`;

  // Context callouts — entry basis / cap from engine outputs (getEngineField),
  // never a placeholder. Falls back to a neutral anchor line when unavailable.
  //
  // FON-60 (60.2) — the judgement clause ("supportive of the entry valuation")
  // is an investment conclusion, and it was drawn from an UNCURATED set: every
  // transaction the extractor found, comparable or not. While nothing has been
  // curated the tile states the arithmetic fact and stops there; once the
  // analyst has chosen a comp set, the conclusion returns and names the set it
  // was computed on.
  const perKeyFact =
    entryPerKey != null && median != null && median > 0
      ? `Underwritten entry basis of ${money0(entryPerKey)} / key sits ${Math.abs((1 - entryPerKey / median) * 100).toFixed(1)}% ${
          entryPerKey <= median ? 'below' : 'above'
        } the median of ${curated ? `the ${selectedCount} selected ${plural(selectedCount, 'comp', 'comps')}` : `all ${comps.length} extracted ${plural(comps.length, 'transaction', 'transactions')}`}.`
      : null;
  const perKeyContext =
    perKeyFact == null
      ? 'Anchor for entry / exit valuation.'
      : curated
        ? `${perKeyFact} ${entryPerKey != null && median != null && entryPerKey <= median ? 'Supportive of' : 'Rich versus'} the entry valuation on that set.`
        : `${perKeyFact} Include the transactions that are genuinely comparable to draw a conclusion from them.`;
  const capFact =
    entryCapPct != null && medianCap != null
      ? `Entry cap of ${entryCapPct.toFixed(2)}% is ${Math.abs(Math.round((entryCapPct - medianCap) * 100))} bps ${
          entryCapPct >= medianCap ? 'above' : 'below'
        } the median${exitCapPct != null ? `; the ${exitCapPct.toFixed(2)}% exit assumption anchors terminal value` : ''}.`
      : null;

  // ── FON-60 (60.3) — a "median" of one observation is not a median ────────
  //
  // Sam: "Current UI shows Median Cap Rate = 7.81% even though only 1 of 28
  // transactions discloses a cap rate and calls it an `Anchor for exit-cap rate
  // selection`." Two observations is the floor for the word median; the
  // observation count is stated at every n; at n = 1 the tile says what the
  // number is — one reported cap rate — and uses neither "median" nor
  // "anchor"; at n = 0 it renders a dash and claims nothing at all.
  const obs = (n: number): string => `${n} ${plural(n, 'observation', 'observations')}`;
  const perKeyTile =
    perKeys.length === 0
      ? {
          testId: 'per-key',
          label: '$ / Key',
          value: '—',
          range: `${obs(0)} — no selected comp discloses a $ / key`,
          context: null,
        }
      : perKeys.length === 1
        ? {
            testId: 'per-key',
            label: 'Reported $ / Key',
            value: money0(perKeys[0]),
            range: obs(1),
            context: `One disclosed $ / key — a single sale, not a distribution. ${subsetNote}`,
          }
        : {
            testId: 'per-key',
            label: 'Median $ / Key',
            value: median != null ? money0(median) : '—',
            range: `Range ${money0(Math.min(...perKeys))} – ${money0(Math.max(...perKeys))} · ${obs(perKeys.length)}`,
            context: perKeyContext,
          };
  const capTile =
    caps.length === 0
      ? {
          testId: 'cap-rate',
          label: 'Cap Rate',
          value: '—',
          range: `${obs(0)} — no selected comp discloses a cap rate`,
          context: null,
        }
      : caps.length === 1
        ? {
            testId: 'cap-rate',
            label: 'Reported Cap Rate',
            value: fmtCap2(caps[0]),
            // Neither the word "median" nor the word "anchor" belongs on a
            // single observation — Sam quoted both back at us. One disclosed
            // cap rate is a fact about one sale, and the tile says only that.
            range: obs(1),
            context: `One disclosed cap rate — a single sale, too thin to carry the exit-cap selection on its own. ${subsetNote}`,
          }
        : {
            testId: 'cap-rate',
            label: 'Median Cap Rate',
            value: fmtCap2(medianCap),
            range: `${caps.length} of ${selectedCount} selected ${plural(selectedCount, 'comp', 'comps')} disclose a cap rate · ${obs(caps.length)}`,
            context: capFact ?? 'Anchor for exit-cap rate selection.',
          };
  const summary = [
    {
      ...perKeyTile,
      allExtracted:
        isSubset && allExtractedMedian != null
          ? `All ${comps.length} extracted: ${money0(allExtractedMedian)}`
          : null,
    },
    {
      ...capTile,
      allExtracted:
        isSubset && allExtractedCap != null
          ? `All ${comps.length} extracted: ${fmtCap2(allExtractedCap)}`
          : null,
    },
  ];

  const sorted = [...comps].sort((a, b) => {
    if (sort === '$ / Key') return (b.price_per_key_usd ?? -Infinity) - (a.price_per_key_usd ?? -Infinity);
    if (sort === 'Cap rate') return (a.cap_rate_pct ?? Infinity) - (b.cap_rate_pct ?? Infinity);
    return 0; // Sale date — preserve the worker's date-sorted order
  });
  const visible = showAll ? sorted : sorted.slice(0, 14);

  const compsCaption =
    'Extracted from Offering Memorandums and market reports in the Data Room';
  const columns: { label: string; align: 'left' | 'right' }[] = [
    // FON-60 (60.1) — Sam: "Add an Include as Comp control per row."
    { label: 'INCLUDE', align: 'left' },
    { label: 'PROPERTY', align: 'left' },
    { label: 'MARKET', align: 'left' },
    { label: 'SALE DATE', align: 'left' },
    { label: 'KEYS', align: 'right' },
    { label: 'SALE PRICE', align: 'right' },
    { label: '$ / KEY', align: 'right' },
    { label: 'CAP RATE', align: 'right' },
    // R-064 — Fee Simple / Ground Lease, only when the OM states it.
    { label: 'INTEREST', align: 'left' },
    { label: 'BUYER', align: 'left' },
    { label: 'SELLER', align: 'left' },
  ];
  const gridCols =
    '76px minmax(210px,1.6fr) minmax(120px,1fr) 96px 62px 108px 100px 84px 106px minmax(150px,1fr) minmax(150px,1fr)';

  const pill = (label: SortKey): CSSProperties => {
    const active = label === sort;
    return {
      fontSize: 11.5,
      fontFamily: 'inherit',
      border: `1px solid ${active ? '#dbe3f5' : '#e2e1dc'}`,
      background: active ? '#eef2fb' : '#fff',
      color: active ? '#2f4a8c' : palette.textSecondary,
      fontWeight: active ? 700 : 500,
      borderRadius: 6,
      padding: '5px 11px',
      cursor: 'pointer',
      whiteSpace: 'nowrap',
    };
  };
  const cellBase: CSSProperties = {
    padding: '7px 12px',
    borderBottom: `1px solid ${palette.hairlineSection}`,
    fontSize: 12,
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Headline anchors */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(300px,1fr))', gap: 14 }}>
        {summary.map((c) => (
          <div key={c.label} data-testid={`comp-tile-${c.testId}`} style={{ background: palette.cardWhite, border: `1px solid ${palette.border}`, borderRadius: 10, padding: '16px 18px' }}>
            <div style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.04em', color: palette.eyebrow, textTransform: 'uppercase', marginBottom: 7 }}>
              {c.label}
            </div>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 26, fontWeight: 700, color: palette.ink, fontVariantNumeric: 'tabular-nums' }}>{c.value}</span>
              <span style={{ fontSize: 11.5, color: palette.textMuted }}>{c.range}</span>
            </div>
            {/* FON-60 (60.3) — at n = 0 the tile makes no claim at all. */}
            {c.context && (
              <div style={{ fontSize: 12, color: '#3a3f47', lineHeight: 1.5, marginTop: 8 }}>{c.context}</div>
            )}
            {/* The worker's whole-set figure stays visible once the analyst
                has narrowed the set, so the curation is legible. */}
            {c.allExtracted && (
              <div style={{ fontSize: 11.5, color: palette.textMuted, marginTop: 6 }}>{c.allExtracted}</div>
            )}
          </div>
        ))}
      </div>

      {/* Comparables grid */}
      <SectionCard
        variant="title"
        title={
          <span style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <span style={{ fontSize: 13.5, fontWeight: 700, color: palette.ink }}>Transaction Comparables</span>
            <span style={{ fontSize: 11, color: palette.textMuted, fontWeight: 400 }}>{compsCaption}</span>
          </span>
        }
        note={
          <span style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            {(['Sale date', '$ / Key', 'Cap rate'] as SortKey[]).map((s) => (
              <button key={s} onClick={() => setSort(s)} style={pill(s)}>
                {s}
              </button>
            ))}
          </span>
        }
      >
        <div style={{ overflowX: 'auto' }}>
          <div style={{ display: 'grid', gridTemplateColumns: gridCols, width: 'max-content', minWidth: '100%' }}>
            {columns.map((h) => (
              <div
                key={h.label}
                style={{
                  padding: '8px 12px',
                  background: palette.inkNavy,
                  color: palette.gridHeaderText,
                  fontSize: 10.5,
                  fontWeight: 600,
                  letterSpacing: '.03em',
                  textAlign: h.align,
                  borderRight: `1px solid ${palette.gridHeaderDivider}`,
                  position: 'sticky',
                  top: 0,
                }}
              >
                {h.label}
              </div>
            ))}
            {visible.map((c, i) => {
              const bg = i % 2 ? palette.surfaceTint : '#fff';
              const buyer = c.buyer_name ?? c.buyer_type ?? null;
              const key = compKey(c);
              const included = selectedKeys.has(key);
              return (
                <div key={`${c.name}-${i}`} style={{ display: 'contents' }}>
                  {/* FON-60 (60.1) — an extracted transaction is not a comp
                      until the analyst says so. Unchecking one recomputes the
                      tiles above and persists on the DEAL (never engine
                      input), so the IC reviewer opens the same comp set. */}
                  <div style={{ ...cellBase, background: bg, overflow: 'visible' }}>
                    <input
                      type="checkbox"
                      checked={included}
                      disabled={savingSelection}
                      onChange={() => void toggleComp(key)}
                      aria-label={`Include ${c.name} as a comp`}
                      style={{ cursor: savingSelection ? 'progress' : 'pointer', margin: 0 }}
                    />
                  </div>
                  {/* FON-60 §4 — the property name is plain text. The old
                      source deep link was a raw worker download URL built from
                      an unvalidated `source_document_id`, which returned
                      "document not found on deal". `source_document_id` /
                      `source_page` stay on the API type and in the export
                      payload for a post-MVP restore. */}
                  <div style={{ ...cellBase, background: bg, color: palette.ink, fontWeight: 600, fontSize: 12.5 }}>
                    {c.name}
                  </div>
                  <div style={{ ...cellBase, background: bg, color: palette.textSecondary }}>{c.market ?? '—'}</div>
                  <div style={{ ...cellBase, background: bg, color: palette.textSecondary }}>{fmtSaleDate(c.sale_date)}</div>
                  <div style={{ ...cellBase, background: bg, color: '#3a3f47', textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                    {c.keys != null ? c.keys.toLocaleString() : '—'}
                  </div>
                  <div style={{ ...cellBase, background: bg, color: '#3a3f47', textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                    {fmtSalePrice(c.sale_price_usd)}
                  </div>
                  <div style={{ ...cellBase, background: bg, color: palette.ink, fontWeight: 600, fontSize: 12.5, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                    {fmtPerKey(c.price_per_key_usd)}
                  </div>
                  <div
                    style={{
                      ...cellBase,
                      background: bg,
                      color: c.cap_rate_pct != null ? palette.ink : MUTED,
                      fontWeight: 600,
                      fontSize: 12.5,
                      textAlign: 'right',
                      fontVariantNumeric: 'tabular-nums',
                    }}
                  >
                    {fmtCap2(c.cap_rate_pct)}
                  </div>
                  <div data-testid="comp-interest" style={{ ...cellBase, background: bg, color: c.interest ? palette.textSecondary : MUTED }}>
                    {c.interest ?? '—'}
                  </div>
                  <div style={{ ...cellBase, background: bg, color: buyer ? palette.textSecondary : MUTED }}>{buyer ?? '—'}</div>
                  <div style={{ ...cellBase, background: bg, color: c.seller ? palette.textSecondary : MUTED }}>{c.seller ?? '—'}</div>
                </div>
              );
            })}
          </div>
        </div>
        <div style={{ padding: '11px 18px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 11.5, color: palette.textMuted }}>
            Showing {visible.length} of {comps.length} comps ·{' '}
            <b style={{ color: palette.ink, fontWeight: 600 }}>
              {selectedCount} of {comps.length} selected as comps
            </b>{' '}
            · sorted by {sort.toLowerCase()}
          </span>
          {comps.length > 14 && (
            <button
              onClick={() => setShowAll((s) => !s)}
              style={{
                background: '#fff',
                border: '1px solid #e2e1dc',
                color: '#3a3f47',
                borderRadius: 6,
                padding: '6px 13px',
                fontSize: 11.5,
                fontWeight: 600,
                cursor: 'pointer',
                fontFamily: 'inherit',
              }}
            >
              {showAll ? 'Show top 14' : `Show all ${comps.length} comps`}
            </button>
          )}
        </div>
      </SectionCard>
    </div>
  );
}

// ─── main ───────────────────────────────────────────────────────────────────
export default function MarketTab({ projectId }: { projectId: number | string }) {
  // One convention — `?tab=market&sub=<slug>`, deep-linkable and back-button
  // correct, with every other query param (`doc`, `focus`, `reviewField`) kept.
  const { sub: tab, setSub: setTab } = useSubTab(SUB_TAB_IDS, 'market-overview');
  const { toast } = useToast();
  const params = useParams();
  const dealId = (params?.id as string | undefined) ?? String(projectId);
  const { deal, refresh: refreshDeal } = useDeal(dealId);
  const liveDeal = !!dealId && !/^\d+$/.test(dealId);

  // Real aggregated STR/CoStar market data.
  // Review pass 2 (F10) — the market fetch has completed for this deal (payload
  // or not): one of the three flags the shared index-span gate reads.
  // Review pass 3 (F18): recorded as the deal id the completed fetch was FOR,
  // so `marketSettled` is false during the very render the id changes in.
  // Review pass 5 (F37): the PAYLOAD is keyed by that id too, and read only
  // when it is this deal's — F19 reset it in a passive effect, so the first
  // committed frame for a new deal still rendered the previous deal's STR
  // trend and comp set under the new header.
  const [marketFetched, setMarketFetched] = useState<{ for: string; data: MarketDataResp | null } | null>(null);
  const marketData = marketFetched?.for === dealId ? marketFetched.data : null;
  const marketSettled = marketFetched?.for === dealId;
  useEffect(() => {
    // F19 — the previous deal's STR / comp set never survives an id change: if
    // the new deal's /market-data returns nothing or fails, there is no data,
    // not another deal's.
    if (!isWorkerConnected() || !liveDeal) { setMarketFetched({ for: dealId, data: null }); return; }
    const ctrl = new AbortController();
    api.market
      .data(dealId, ctrl.signal)
      .then((d) => { if (!ctrl.signal.aborted) setMarketFetched({ for: dealId, data: (d as MarketDataResp | null) ?? null }); })
      .catch(() => { if (!ctrl.signal.aborted) setMarketFetched({ for: dealId, data: null }); });
    return () => ctrl.abort();
  }, [dealId, liveDeal]);

  // Worker market overview (submarket label / keys, the Supply Pipeline rows).
  // F37: keyed by the deal id it was fetched FOR, like the market data — the
  // previous deal's pipeline rows never render under the new deal's header.
  const [workerMarketFetched, setWorkerMarketFetched] = useState<{ for: string; data: WorkerMarketOverview } | null>(null);
  const workerMarket = workerMarketFetched?.for === dealId ? workerMarketFetched.data : null;
  useEffect(() => {
    if (!isWorkerConnected() || !liveDeal) return;
    const ctrl = new AbortController();
    api.market
      .overview(dealId, ctrl.signal)
      .then((d) => { if (d && !ctrl.signal.aborted) setWorkerMarketFetched({ for: dealId, data: d as WorkerMarketOverview }); })
      .catch(() => {});
    return () => ctrl.abort();
  }, [dealId, liveDeal]);

  // Transaction comps (extracted from OMs). F37: keyed by deal id as above.
  const [workerCompsFetched, setWorkerCompsFetched] = useState<{ for: string; data: TransactionCompsResult | null } | null>(null);
  const workerComps = workerCompsFetched?.for === dealId ? workerCompsFetched.data : null;
  useEffect(() => {
    if (!isWorkerConnected() || !liveDeal) return;
    const ctrl = new AbortController();
    api.market
      .transactionComps(dealId, ctrl.signal)
      .then((res) => { if (!ctrl.signal.aborted) setWorkerCompsFetched({ for: dealId, data: res }); })
      .catch(() => {});
    return () => ctrl.abort();
  }, [dealId, liveDeal]);

  // Per-value provenance — consulted for the origin dot where an engine field
  // matches; market-derived values fall back to their derived origin.
  const [dealProv, setDealProv] = useState<DealProvenanceResponse | null>(null);
  useEffect(() => {
    if (!isWorkerConnected() || !liveDeal) return;
    const ctrl = new AbortController();
    api.deals
      .provenance(dealId, ctrl.signal)
      .then((p) => { if (p) setDealProv(p); })
      .catch(() => {});
    return () => ctrl.abort();
  }, [dealId, liveDeal]);
  const stateOf = (engine: EngineName, path: string, fallback: ValueState): ValueState =>
    (dealProv?.engines?.[engine]?.[path]?.state as ValueState | undefined) ?? fallback;

  // Engine outputs — entry basis / cap for the comps context callouts.
  const { outputs, settled: outputsSettled } = useEngineOutputs(dealId);
  // QA round 6 (Sam, 2026-12-11) — the Index Analysis series span the Index
  // Summary link and the sub-tab caption print ("2019–2030"), from the SAME
  // inputs the Index Analysis subtitle derives it from (`indexSeriesInputs` /
  // `indexSeriesSpan`): the revenue engine's deal years and horizon, the
  // subject's document years, the STR TTM anchor. Both sentences used to carry
  // a hard-coded "2019–2033". Null until the market data, the engine outputs
  // and the historical baseline have all SETTLED — the sentence then omits the
  // span rather than printing a placeholder or a span that flips as data lands.
  // Review (F7): settled, not `outputs != null` — a deal with documents but no
  // run has null outputs for good, and its span (the document years) must
  // print here exactly as the Index Analysis subtitle prints it; and the
  // baseline's own `settled` flag, so a null baseline is never read as "no
  // documents" while its request is still in flight.
  const { baseline: historicalBaseline, settled: baselineSettled } = useHistoricalBaseline(
    liveDeal ? dealId : null,
  );
  const entryPerKey = getEngineField<number>(outputs, 'capital', 'price_per_key') ?? null;
  const entryCapRaw = getEngineField<number>(outputs, 'capital', 'entry_cap_rate') ?? null;
  const exitCapRaw = getEngineField<number>(outputs, 'returns', 'exit_cap_rate') ?? null;
  // Engine cap rates are fractions (0.075); the median from the comps endpoint
  // is already a percent (7.5). Normalize both to percent for the callout math.
  const asPct = (v: number | null): number | null => (v == null ? null : v <= 1 ? v * 100 : v);
  const entryCapPct = asPct(entryCapRaw);
  const exitCapPct = asPct(exitCapRaw);

  const strTrend = marketData?.str_trend ?? null;
  // Review pass 2 (F10) — the ONE gate the Index Analysis subtitle also passes
  // (`indexSeriesSpanReady`): the two surfaces cannot disagree on whether to
  // print the span. Review pass 4 (F31): settled flags only — a same-deal
  // refresh keeps the span; a first load or an id switch hides it.
  const indexSeriesInputsLoaded = indexSeriesSpanReady({ marketSettled, outputsSettled, baselineSettled });
  const seriesSpan = indexSeriesInputsLoaded ? indexSeriesSpan(indexSeriesInputs(outputs, historicalBaseline, strTrend)) : null;
  const hasStr = !!(strTrend && (strTrend.subject_occupancy_pct != null || strTrend.subject_adr_usd != null));
  const derivedComp = deriveCompSet(strTrend);
  // FON-61 (E-009) — ONE derivation for the hotel count AND the keys: the
  // worker's `comp_set` block (active hotels of the STR roster; closed ones
  // listed and excluded from both). Fallback on an older worker = the roster
  // rows the keys are summed over — never `comp_set_size`, the report's
  // rollup, which counts closed hotels the keys exclude (344 keys / "5 hotels").
  // FON-60 — the `/market-data` roster IS the same union the worker's block
  // is derived from, and the fallback sum is the very function Index
  // Analysis's "Keys" row uses (`compSetKeys`), so the two surfaces cannot
  // disagree (Sam 2026-11-16: 978 keys on Market Overview, 344 on Index
  // Analysis, from two rosters).
  const compSetBlock = workerMarket?.comp_set ?? null;
  const rosterKeySum = compSetKeys(strTrend);
  const rosterCount = strTrend?.compset?.filter((c) => c.status !== 'closed').length || null;
  const compKeyCount = compSetBlock?.active_keys ?? rosterKeySum;
  const activeHotelCount = compSetBlock?.active_count ?? rosterCount;

  const overrides = (deal?.field_overrides ?? {}) as Record<string, unknown>;
  // FON-116 — the benchmark the topline resolved, named on the Subject vs.
  // Comp Set card (the retired "Use STR rates" switch is gone).
  const toplineStatus = useToplineStatus();
  const occSrc = useSource('starting_occupancy');
  const adrSrc = useSource('starting_adr');
  // FON-61 (61.1) — the Base Year the model ACTUALLY uses. First choice is the
  // revenue engine's ``years[0]``, which is the very row Financials →
  // Projections renders as "Base Year (Year 1)"; the resolved assumption is the
  // fallback before a run has landed. Never the comp set — that was the bug.
  const revenueYears = getEngineField<{ occupancy?: number; adr?: number }[]>(
    outputs,
    'revenue',
    'years',
  );
  const finiteOr = (v: unknown): number | null =>
    typeof v === 'number' && Number.isFinite(v) ? v : null;
  const baseYearOccRaw =
    finiteOr(revenueYears?.[0]?.occupancy) ?? finiteOr(occSrc?.value);
  const baseYearOccPct = baseYearOccRaw == null ? null : occPct(baseYearOccRaw);
  // A year the hotel is closed throughout sells no rooms, so it has no rate.
  const baseYearAdr = baseYearOccRaw === 0 ? null : finiteOr(revenueYears?.[0]?.adr) ?? finiteOr(adrSrc?.value);
  // ── FON-60 (60.1) — the comp selection lives on the DEAL ────────────────
  //
  // Same ``field_overrides`` channel as the STR seed, and deliberately NOT the
  // same consequence: this key is on the worker's ``_OVERRIDE_NON_ENGINE_KEYS``
  // skip list, so it never reaches engine input and there is nothing to re-run.
  // Curating the comp set moves the Market tab's summary tiles and nothing else
  // in the model.
  const selectedComps = readSelectedComps(overrides);
  const persistSelectedComps = async (keys: string[]) => {
    // The PATCH sends the WHOLE blob, so writing before the deal row has
    // loaded would send ``{}`` plus this key and drop every other override.
    // Refuse instead — the analyst re-clicks a moment later.
    if (!deal) {
      toast('Still loading this deal — try again in a moment', { type: 'error' });
      return;
    }
    const next = { ...overrides, [SELECTED_COMPS_KEY]: { value: keys, note: SELECTED_COMPS_NOTE } };
    try {
      await api.deals.update(dealId, { field_overrides: next });
      refreshDeal();
    } catch {
      toast('Could not save the comp selection', { type: 'error' });
    }
  };

  const submarketLabel = deal?.city ?? workerMarket?.market ?? null;
  const compCount = workerComps?.comps.length ?? null;
  const tabCaption =
    tab === 'market-overview'
      ? `STR · CoStar Hospitality${activeHotelCount ? ` — ${activeHotelCount}-property comp set` : ''}`
      : tab === 'transaction-comps'
        ? compCount != null
          ? `${compCount} comp${compCount === 1 ? '' : 's'} extracted from OMs`
          : 'Extracted from Offering Memorandums'
        : seriesSpan
          ? `Subject vs. competitive set · ${seriesSpan}`
          : 'Subject vs. competitive set';
  const ttmLabel = 'TTM';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Intro card (canonical copy) */}
      <div
        style={{
          background: palette.cardWhite,
          border: `1px solid ${palette.border}`,
          borderRadius: 10,
          padding: '12px 16px',
          display: 'flex',
          flexDirection: 'column',
          gap: 3,
        }}
      >
        <span style={{ fontSize: 13.5, fontWeight: 700, color: palette.ink }}>Market</span>
        <span style={{ fontSize: 12.5, color: palette.textSecondary, lineHeight: 1.55, maxWidth: 960 }}>
          What&apos;s happening in this submarket — recent performance trends, the supply pipeline, demand
          drivers, and recent sales of comparable hotels. The basis for your projections and exit valuation.
        </span>
      </div>

      <SubTabNav
        items={SUB_TABS.map((s) => ({ id: s.id, label: s.label }))}
        activeId={tab}
        onSelect={(id) => setTab(id as SubTab)}
        caption={tabCaption}
      />

      {tab === 'market-overview' &&
        (hasStr && strTrend ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <SubmarketSnapshot
              derivedComp={derivedComp}
              compSet={compSetBlock}
              rosterCount={rosterCount}
              compKeyCount={compKeyCount}
              blend={workerMarket?.ttm_blend ?? null}
              blendFailed={workerMarket?.ttm_blend_failed === true}
              demand={workerMarket?.demand_growth ?? null}
              supply={workerMarket?.supply_growth ?? null}
              submarketLabel={submarketLabel}
            />
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(430px,1fr))', gap: 14 }}>
              <HistoricalMarketPerf derivedComp={derivedComp} ttmLabel={ttmLabel} />
              <MonthlyTtmCard seasonality={null} />
            </div>
            <SubjectVsCompSet
              strTrend={strTrend}
              derivedComp={derivedComp}
              compSet={compSetBlock}
              activeCount={activeHotelCount}
              compKeyCount={compKeyCount}
              baseYearOccPct={baseYearOccPct}
              baseYearAdr={baseYearAdr}
              toplineLabel={
                toplineStatus && toplineStatus.benchmark_level !== 'none' ? toplineStatus.benchmark_label : null
              }
              growthOnly={isGrowthOnly(toplineStatus)}
              dealId={dealId}
              subjectState={stateOf('revenue', 'year1_occupancy', 'document_sourced')}
            />
            <IndexSummary
              strTrend={strTrend}
              onOpenIndex={() => setTab('index-analysis')}
              state={stateOf('revenue', 'rgi_revpar_index', 'document_sourced')}
              seriesSpan={seriesSpan}
            />
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(400px,1fr))', gap: 14 }}>
              <SupplyPipeline compKeyCount={compKeyCount} supply={workerMarket?.supply_growth ?? null} />
              <DemandDrivers />
            </div>
          </div>
        ) : (
          <div
            style={{
              background: palette.cardWhite,
              border: `1px solid ${palette.border}`,
              borderRadius: 10,
              padding: '64px 24px',
              textAlign: 'center',
            }}
          >
            <div
              style={{
                width: 48,
                height: 48,
                borderRadius: 10,
                background: 'rgba(176,175,170,.18)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                margin: '0 auto 16px',
              }}
            >
              <MapPinned size={20} color={palette.textFaint} />
            </div>
            <h3 style={{ fontSize: 15, fontWeight: 700, color: palette.ink, margin: 0 }}>No market data yet</h3>
            {submarketLabel && (
              <p style={{ fontSize: 12, color: palette.textSecondary, marginTop: 6, fontWeight: 600 }}>{submarketLabel}</p>
            )}
            <p style={{ fontSize: 12.5, color: palette.textMuted, marginTop: 4, maxWidth: 460, marginInline: 'auto', lineHeight: 1.6 }}>
              We don&apos;t have benchmark data for this submarket yet. Open the Data Library to add it (paste in
              an STR report or attach a saved market).
            </p>
            <Link
              href="/data-library?tab=market"
              style={{
                display: 'inline-block',
                marginTop: 16,
                background: palette.inkNavy,
                color: '#fff',
                borderRadius: 6,
                padding: '8px 16px',
                fontSize: 12.5,
                fontWeight: 600,
                textDecoration: 'none',
              }}
            >
              Open Data Library
            </Link>
          </div>
        ))}

      {tab === 'transaction-comps' && (
        <TransactionCompsSection
          workerComps={workerComps}
          dealId={dealId}
          entryPerKey={entryPerKey}
          entryCapPct={entryCapPct}
          exitCapPct={exitCapPct}
          storedSelection={selectedComps}
          onPersistSelection={persistSelectedComps}
        />
      )}

      {tab === 'index-analysis' && <IndexAnalysisSection dealId={dealId} />}
    </div>
  );
}
