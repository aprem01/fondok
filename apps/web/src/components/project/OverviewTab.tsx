'use client';

/**
 * Overview tab — canonical rebuild against `design/canonical/Overview Tab v3.dc.html`.
 *
 * "The deal on one page — what you're buying, how it's capitalized, when each
 * milestone lands, and the returns that fall out of it." Built entirely from
 * the shared design system (`@/components/design`) — KpiTile · SectionCard ·
 * ProvenanceDot · WhereThisCameFrom · tokens — and driven by real engine
 * outputs read through `getEngineField` (never prototype placeholders).
 *
 * DEAL-TYPE-AWARE (v3): the section set + KPI tiles switch on the deal's
 * `deal_type` (+ `return_profile`):
 *   development         → Project · Sources & Uses · Land/Site ·
 *                         Development Budget · Construction Financing ·
 *                         Opening & Stabilization · Exit · Development Timeline
 *   acquisition · core  → Property · Sources & Uses · Entry · Capitalization ·
 *                         Exit · Transaction Timeline
 *   acquisition · value-add → Property · Sources & Uses · Entry Valuation ·
 *                         Renovation/CapEx · Capitalization · Stabilization ·
 *                         Exit · Transaction Timeline
 * Fields an engine doesn't emit render as "awaiting data" em-dashes.
 *
 * FON-59 TESTER ROUND (Eshan / Rani):
 *   R-052 — an Unlevered IRR tile (`returns.unlevered_irr`) sits beside
 *           Levered IRR in every KPI set; testers are told not to upload
 *           debt, so the unlevered figure is their stable basis.
 *   R-053 — KPI tiles reserve a fixed label slot (`KpiTile alignValues`) so a
 *           wrapped label never shifts its number off the row's baseline.
 *   R-054 — Property Type reads the OM's `property_overview.property_type`
 *           off the market overview payload; Floors is a reasoned dash — the
 *           extraction catalog has no floors / stories field.
 *   R-055 — Management Fee / Franchise Fee left the Property summary (they
 *           stay in the P&L and the model).
 *   R-056 — Sources & Uses sits directly under Property, Sources left /
 *           Uses right.
 *   R-058 — the Exit section's reversion row is labelled Exit NOI
 *           (`returns.terminal_noi_usd` ?? `terminal_noi`).
 *
 * OWNERSHIP (design + DESIGN_MAP): Acquisition / Reversion / Financing rows are
 * READ-ONLY / linked — operating overrides stay owned by Financials, debt by
 * Debt. The only assumptions edited here are the Investment Profile (deal type,
 * brand, positioning, and — FON-68 — the return targets:
 * Target LIRR with its return-profile preset / Target MOIC / Target Stabilized
 * Yield on Cost), and a deal-type change routes through a
 * confirmation ("Update model") before the model re-runs.
 *
 * RETURN TARGETS (FON-68): `deal.target_irr` / `deal.target_moic` are analyst
 * inputs and the single source of truth for the Return benchmark strip and
 * the Returns → Pricing Max Price Solver. The returns-profile band ("12-18%")
 * is only a suggestion — "Use profile midpoint" writes it explicitly; nothing
 * defaults. Saving a target never re-runs the model (benchmark only).
 * R-049: ONE control, "Target LIRR (levered IRR)" — the return-profile select
 * is its preset (choosing one writes `return_profile` + the band's midpoint as
 * `target_irr`), and the number stays editable. R-050: "Target Stabilized
 * Yield on Cost" persists as `field_overrides.target_stabilized_yoc` and is
 * compared (Pass / Short) to the derived stabilized-year yield on cost.
 *
 * TESTER ROUND R-051 / R-061:
 *   R-051 — the KPI area is two comparable sets: ASKING (the seller's asking
 *           price — the OM's `asking_price.headline_price_usd` when extracted,
 *           else the modeled price, labelled with its source) and BIDDING (the
 *           price whose levered IRR equals Target LIRR, solved backward by the
 *           existing max-price solver — GET /analysis/{id}/pricing/asking-vs-bid).
 *           No Target LIRR → the Bidding set reads "Set Target LIRR to solve".
 *   R-061 — the former Returns tab is the "Returns" section at the foot of
 *           this tab (`ReturnsSection`, anchor `#overview-returns`); legacy
 *           Returns-tab links (`tab` = returns) redirect here.
 *
 * PROVENANCE: dots + the anchored "Where this came from" popover read the real
 * per-value `state` / formula / inputs from GET /deals/{id}/provenance via
 * `useTraceGraph`, falling back to the canonical semantic kind.
 * The Data Key strip is mounted once in `page.tsx` — no per-tab legend here.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { useRouter, useParams } from 'next/navigation';
import { AlertTriangle } from 'lucide-react';
import { useToast } from '@/components/ui/Toast';
import { fmtCurrency, fmtPct, fmtMillions } from '@/lib/format';
import { PL_SUB_LABEL, TAB_LABEL } from '@/lib/projectTabs';
import { getEngineField, useEngineOutputs } from '@/lib/hooks/useEngineOutputs';
import { asDealYears, dealYearLabel } from '@/lib/dealYears';
import { useDeal } from '@/lib/hooks/useDeal';
import { useEngineRun } from '@/lib/hooks/useEngineRun';
import { useTraceGraph } from '@/lib/hooks/useValueTrace';
import { Refused, useRefusal, REFUSAL_GLYPH } from '@/components/help/Refused';
import type { ReasonCode } from '@/components/help/Refused';
import { useSource } from '@/lib/hooks/useDealProvenance';
import { HOLD_DEAL_TYPE_DEFAULT_EXPLANATION, headlineReturns, holdDefaultBadge } from '@/lib/engines/returns';
import { sourceLabel } from '@/lib/provenance';
import PurchasePriceField from './PurchasePriceField';
import { RevenueBasisEntry } from './pl/Topline';
import { revenueBasisRefusal } from '@/lib/topline';
import { useToplineStatus } from '@/lib/hooks/useToplineStatus';
import {
  ENTRY_CAP_FORMULA,
  entryCapLabel,
  PURCHASE_PRICE_INPUT_FROM,
  PURCHASE_PRICE_KEY,
  entryCapRate,
  ENTRY_CAP_SUB,
  ON_EARLIER_RUN,
  ENTRY_CAP_NO_PRICE_DEFINITION,
  ENTRY_CAP_NOT_YET_OPEN_DEFINITION,
  ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION,
  entryCapSub,
  entryNoiInputLabel,
  entryNoiRowNote,
  ENTRY_NOI_BASIS,
  IN_PLACE_CAP_LABEL,
  IN_PLACE_CAP_MISSING,
  IN_PLACE_CAP_SUB,
  NOT_YET_OPEN,
  ON_UNDISPLACED_YEAR_ONE,
  closedAtEntry,
  inPlaceCap,
  resolvePurchasePrice,
} from '@/lib/purchasePrice';
import { returnProfiles, positioningTiers, brandFamilies, brandDefaultPositioning, brandPositioningLabel } from '@/lib/catalogs';
import {
  KpiTile,
  SectionCard,
  ProvenanceDot,
  WhereThisCameFrom,
  palette,
  prov,
  popoverKind,
  fontStack,
  NO_OP_EDIT_MESSAGE,
  InlineEditControls,
  type WhereThisCameFromProps,
} from '@/components/design';
import EntryNoiDisclosure from '@/components/project/EntryNoiDisclosure';
import { isNoOpEdit } from '@/lib/fieldValue';
import { applyOverridePatch, overrideEnvelope, overrideNoteFor, NOTE_REQUIRED_MESSAGE } from '@/lib/overrideNote';
import { DEAL_TYPE_OPTIONS, normalizeDealType, isDevelopmentLike, dealTypeLabel, type DealTypeId } from '@/lib/dealTypes';
import { operatingModelLabel } from '@/lib/operatingModel';
import { positioningSourceChip } from '@/lib/positioningSource';
import {
  noiBeforeReserveLabel,
  stabilizedYearBlock,
  stabilizedCashNoiMargin,
  stabilizationBadge,
  stabilizationDetectedHint,
  stabilizationSignalNote,
  stabilizationYearLabel,
  stabilizationAnchorLabel,
  stabilizationAnchorFallbackNote,
  NOI_BEFORE_RESERVE_DEFINITION,
  STABILIZED_NOI_LABEL,
  STABILIZED_NOI_MARGIN_LABEL,
  YIELD_ON_COST_LABEL,
  YIELD_ON_COST_FORMULA,
  EXIT_NOI_LABEL,
  exitNoiLabel,
  type StabilizedYearBlock,
} from '@/lib/engines/noi';
import { ReturnsSection } from './ReturnsTab';
import { MarketSubmarketField, type MarketSubmarketPatch } from './MarketSubmarketField';
import {
  api,
  isWorkerConnected,
  WorkerError,
  workerErrorMessage,
  type AskingVsBidResponse,
  type PriceScenario,
  type EngineOutputsResponse,
  type MarketOverviewResult,
  type PropertyNameOriginal,
  type TimelineResponse,
  type ValueState,
} from '@/lib/api';

// ─── Canonical value vocabulary (design/canonical/Overview Tab v3.dc.html) ────
// doc → document sourced · linked → owned by another engine/module · input →
// editable assumption · calc → calculated by Fondok · awaiting → not in yet.
type ValueKind = 'doc' | 'linked' | 'input' | 'calc' | 'awaiting';
type Cfg = 'va' | 'core' | 'dev';

/** Row value color — mirrors the canonical `colorFor()` (BLUE/GREEN/GRAY/BLACK/MUTED). */
function valueColor(kind: ValueKind, bold: boolean, overridden: boolean): string {
  if (overridden) return prov.blue;
  if (bold) return prov.black;
  if (kind === 'input') return prov.blue;
  if (kind === 'linked' || kind === 'doc') return prov.green;
  if (kind === 'awaiting') return prov.muted;
  return prov.gray;
}

/** Provenance-dot state — the real /provenance `state` wins, else the canonical kind. */
function kindToState(kind: ValueKind): ValueState {
  switch (kind) {
    case 'doc': return 'document_sourced';
    case 'linked': return 'linked';
    case 'input': return 'assumption';
    case 'awaiting': return 'awaiting_data';
    default: return 'calculated';
  }
}

const KIND_LABEL: Record<ValueKind, string> = {
  doc: 'Document sourced', linked: 'Linked', input: 'Assumption',
  calc: 'Calculated', awaiting: 'Awaiting data',
};
const KIND_POPOVER_COLOR: Record<ValueKind, string> = {
  doc: popoverKind.document_sourced, linked: popoverKind.linked,
  input: popoverKind.editable_assumption, calc: popoverKind.calculated,
  awaiting: palette.textMuted,
};

interface RowProvInput { name: string; from: string; kind: ValueKind }

interface RowDef {
  id: string;
  label: string;
  kind: ValueKind;
  /** Formatted display string (Overview rows are read-only / linked). */
  value: string;
  /** Resolved provenance state — drives the leading dot + review flag. */
  state: ValueState;
  bold?: boolean;
  overridden?: boolean;
  /** Where this came from — popover payload. */
  docName?: string;
  docPage?: string;
  linkLabel?: string;   // originating module (linked rows)
  linkTab?: string;     // deep-link target for the popover action
  /** Sub-tab slug on that target — `?tab=<linkTab>&sub=<linkSub>` (FON-59 #4). */
  linkSub?: string;
  formula?: string;     // human formula (calc rows)
  formulaNumbers?: string;
  inputs?: RowProvInput[];
  /** Provenance trace lookup (engine, dotted output path) for real formula/state. */
  trace?: { engine: 'capital' | 'returns' | 'debt' | 'expense'; path: string };
  /** Explicit popover "where" (wins over docPage / docName). */
  where?: string;
  /** Popover sub-line under the value — what this field is and how it behaves. */
  sub?: string;
  /** Visible secondary line under the row LABEL (small, muted) — a one-line
   *  basis definition the row carries without hover (FON-44 / FON-82). */
  labelSub?: string;
  /**
   * FON-59 — the `deal.field_overrides` key this row's worker read honors.
   * Declaring it enables Override / Restore on the row. Wire it ONLY to rows
   * whose backend path applies the override (Property Name today); keys /
   * brand / city are deal columns synced from extraction and stay off it.
   */
  overridePath?: string;
  /** The document-extracted value an override replaced (+ its source). */
  original?: { value: string; docName?: string | null; page?: number | null };
  /** FON-59 — analyst-input row persisted to a deal column (Project Name → deals.name). */
  dealField?: 'name';
  /**
   * Phase 4.4 — the canonical assumption key whose refusal explains this
   * row's dash. Set it ONLY where the dash is attributable to exactly one
   * key the worker tags in ``assumption_sources.reasons``; a row without it
   * (or whose value is not the bare glyph) renders as it always has.
   */
  reasonKey?: string;
  /**
   * A reason the ROW itself knows without asking the worker — used where the
   * dash is structural (e.g. no stabilization year exists yet), so the
   * explanation shows before any run tags the key. `reasonKey` wins once the
   * worker does tag it.
   */
  reason?: ReasonCode;
  /**
   * Case-specific prose shown under the reason's own explanation (the
   * `Refused` `detail` line) — for a structural dash whose cause this row can
   * name precisely (Floors: the catalog has no such field).
   */
  reasonDetail?: string;
  /**
   * W5 "price" — an inline editor rendered in place of `value` (the Purchase
   * Price row). `value` stays the plain-text form the popover prints.
   */
  valueNode?: ReactNode;
}

/** R-050 — the field_overrides key holding the analyst's Target Stabilized Yield on Cost. */
export const TARGET_YOC_KEY = 'target_stabilized_yoc';

/** FON-59 — the field_overrides key the worker's market_overview honors as the Property Name. */
const PROPERTY_NAME_OVERRIDE_PATH = 'property_overview.name';

/** Read a string out of a field_overrides entry ({value, note} or bare string); blank → null. */
function overrideText(overrides: Record<string, unknown>, path: string): string | null {
  const raw = overrides[path];
  const v = raw != null && typeof raw === 'object' && 'value' in (raw as object) ? (raw as { value?: unknown }).value : raw;
  return typeof v === 'string' && v.trim() ? v.trim() : null;
}

interface PropertyMeta {
  name: string | null;
  nameOriginal: PropertyNameOriginal | null;
  nameSource: 'analyst_override' | 'document' | null;
  year_built: number | null;
  gba_sf: number | null;
  labor: string | null;
  /** FON-59 R-054 — the OM's own classification (`property_overview.property_type`). */
  property_type: string | null;
  trailingOcc: number | null;
  trailingAdr: number | null;
  /** QA round 5 — which trailing-twelve the pair is (see `TRAILING_12_BASIS_LABEL`); null on an older worker / no source. */
  trailingBasis: Trailing12Basis | null;
  /** Review 11 — the worker's wording of the basis (null: older worker → `TRAILING_12_BASIS_LABEL`). */
  trailingBasisLabel: string | null;
  /** Review 4 — distinct monthly STR rows with both occupancy and ADR (null: unknown / none). */
  trailingMonths: number | null;
  /** Review 10 — monthly STR rows on file, complete or not (null: older worker / none). */
  trailingRowsOnFile: number | null;
  /**
   * Review 7 (important B) — the worker ANSWERED the trailing-twelve question
   * (its response carries the `trailing_12_basis` key, null included). False
   * while the fetch is pending or failed, in mock mode, and on an older worker
   * — states in which "no STR source" would be an invented claim. Review 8:
   * also false when the worker says its STR read failed (`trailing_12_read_failed`).
   */
  trailingAnswered: boolean;
}
const EMPTY_META: PropertyMeta = {
  name: null, nameOriginal: null, nameSource: null, year_built: null, gba_sf: null, labor: null, property_type: null, trailingOcc: null, trailingAdr: null, trailingBasis: null, trailingBasisLabel: null, trailingMonths: null,
  trailingRowsOnFile: null,
  trailingAnswered: false,
};

type Trailing12Basis = NonNullable<MarketOverviewResult['trailing_12_basis']>;

/**
 * QA round 5 (Sam, 2026-12-07, deal b67bfdee) — the Overview printed the
 * unweighted mean of the twelve STR monthly rows (83.0% / $229) while Index
 * Analysis printed the STR report's stated TTM line (82.9% / $233). The worker
 * now resolves one trailing-twelve (`resolve_trailing_12`) and names its basis;
 * the row prints that basis under its label so the two tabs read as one figure.
 *
 * Review 11 (nit D): the worker is the single source of this wording
 * (`TRAILING_12_BASIS_LABEL` in `apps/worker/app/api/market.py`, sent as
 * `trailing_12_basis_label`); this copy is printed only for an older worker
 * that sends the basis without its label, and `trailing12BasisLabelMirror.test.ts`
 * fails the suite if the two drift apart.
 */
export const TRAILING_12_BASIS_LABEL: Record<Trailing12Basis, string> = {
  str_ttm: 'STR TTM — the report\'s stated trailing-twelve-month subject line',
  // Review 7 (nit E): the worker gates on twelve distinct monthly rows and
  // averages the latest twelve — it does not check that they are consecutive
  // months, so the label claims a count of rows, not a twelve-month window.
  // Review 13 (nit C): the twelve are the latest COMPLETE rows (occupancy and
  // ADR both extracted), not the latest twelve on file — the label says so.
  monthly_average: 'mean of the latest 12 monthly STR rows with both occupancy and ADR (no stated TTM line)',
};

/**
 * Review 4 (important B) — the worker never prints a shorter average under a
 * "Trailing-12" heading: fewer than twelve monthly STR rows and no stated TTM
 * line give a dash, and this line says how many rows there were.
 */
/** Review 6 (nit C) — a half-stated STR TTM line: the row's sub names the metric the line lacks. */
export function trailing12HalfStatedNote(missing: 'occupancy' | 'adr'): string {
  return missing === 'adr' ? 'ADR not stated on the TTM line' : 'Occupancy not stated on the TTM line';
}

/** Review 6 (nit C) — the Trailing-12 dash when the deal has no STR source at all. */
export const TRAILING_12_NO_STR_SOURCE =
  'No STR report with a stated TTM subject line or a monthly series is on the deal, so there is no trailing-twelve to read.';

export function trailing12ShortHistoryLabel(months: number, rowsOnFile?: number | null): string {
  // Review 10 (important C): `months` counts the rows with BOTH occupancy and
  // ADR; when the worker also says how many rows are on file the line says
  // "N of M … carry both", so twelve RevPAR-only rows never read as "0 rows on
  // file". An older worker (no on-file count) keeps the plain count.
  if (rowsOnFile != null && Number.isFinite(rowsOnFile) && rowsOnFile >= months) {
    return `${months} of ${rowsOnFile} monthly STR ${rowsOnFile === 1 ? 'row carries' : 'rows carry'} both occupancy and ADR — no twelve-month window to average, and no stated TTM line`;
  }
  return `${months} monthly STR ${months === 1 ? 'row' : 'rows'} on file — no twelve-month window to average, and no stated TTM line`;
}

/**
 * FON-59 R-054 — why the Floors row is a dash. The extraction catalog
 * (apps/worker/app/ontology/concepts.yaml) has no floors / stories concept,
 * so no document on any deal can populate it; `number_of_buildings` is a
 * different fact and is never shown in its place.
 */
const FLOORS_NOT_IN_OM =
  'Not stated in the OM — the extraction catalog has no floors / stories field, so this row cannot be read from documents.';

/** FON-59 / R-048 — why the Existing brand row is a dash. */
const EXISTING_BRAND_NOT_SET =
  'No existing brand was entered at deal creation and none has been read from the Offering Memorandum yet.';
/** FON-59 / R-048 — the Proposed brand dash: optional, analyst-only. */
const PROPOSED_BRAND_NONE = 'None selected';
/** R-025 — the Operating Model row's reason when none was captured. */
const OPERATING_MODEL_NONE = 'Not captured at deal creation';

/** FON-59 R-058 / FON-44 (R-059) — the Exit section's reversion-NOI row: one
 *  row, both names. The label is shared with Returns (Exit Value tile, Exit
 *  Assumptions card) through lib/engines/noi.ts so the two never drift;
 *  re-exported here for the callers and tests that import it from this tab. */
export { EXIT_NOI_LABEL, exitNoiLabel };

/** Slug of a title — the stable test hook for one section / tile. */
const slug = (s: string): string => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

interface RowsSection {
  kind: 'rows';
  title: string;
  note?: string;
  /** Header link — `sub` names the target's sub-tab (`?tab=pl&sub=projections`). */
  action?: { label: string; tab: string; sub?: string };
  /**
   * A notice rendered ABOVE the rows, for when the whole section is dashes
   * for one nameable reason the analyst can act on. The header `note` slot is
   * taken by `action` on exactly the sections that need this, and a per-row
   * refusal code explains one dash at a time — neither tells someone looking
   * at six dashes what to do about it.
   */
  banner?: { testId: string; text: string };
  /** FON-130 — the engine's sentences on the Entry NOI, under the section's rows. */
  entryDisclosure?: boolean;
  rows: RowDef[];
}
interface SuSection { kind: 'su'; title: string }
interface TimelineSection { kind: 'timeline'; title: string }
type SectionSpec = RowsSection | SuSection | TimelineSection;

// FON-41 / R-047 — shared vocabulary (lib/dealTypes): Acquisition,
// Development, Adaptive Reuse. Adaptive Reuse takes the Development config.
const DEAL_TYPES = DEAL_TYPE_OPTIONS;

/** Section titles for the deal-type-change confirmation ("Sections after the change"). */
function sectionTitles(cfg: Cfg): string {
  if (cfg === 'dev') {
    return ['Project', 'Sources & Uses', 'Land / Site Acquisition', 'Development Budget',
      'Construction Financing', 'Opening & Stabilization', 'Exit', 'Development Timeline'].join(' · ');
  }
  if (cfg === 'core') {
    return ['Property', 'Sources & Uses', 'Entry', 'Capitalization',
      'Exit', 'Transaction Timeline'].join(' · ');
  }
  return ['Property', 'Sources & Uses', 'Entry Valuation', 'Renovation / CapEx', 'Capitalization',
    'Stabilization', 'Exit', 'Transaction Timeline'].join(' · ');
}

export default function OverviewTab({ projectId }: { projectId: number | string }) {
  const router = useRouter();
  const params = useParams();
  const { toast } = useToast();
  const dealId = (params?.id as string | undefined) ?? String(projectId);
  const isMockId = /^\d+$/.test(dealId);
  const liveMode = isWorkerConnected() && !isMockId;

  const { outputs } = useEngineOutputs(dealId);
  const { deal, refresh: refreshDeal } = useDeal(dealId);

  // Computed-value provenance graphs — the dot + popover read the real
  // /provenance `state` / formula / inputs, falling back to the canonical kind.
  const capitalTrace = useTraceGraph('capital');
  const returnsTrace = useTraceGraph('returns');
  const debtTrace = useTraceGraph('debt');
  const expenseTrace = useTraceGraph('expense');
  // FON-101 — where the renovation budget came from (OM broker · PIP / CapEx
  // document · analyst override), off the deal's provenance map; the
  // Renovation KPI tile names it after the per-key figure.
  const renoSource = useSource('renovation_budget');
  const priceSource = useSource(PURCHASE_PRICE_KEY);
  const holdDealTypeBadge = holdDefaultBadge(useSource('hold_years')?.source);
  const traceGet = useCallback(
    (engine: 'capital' | 'returns' | 'debt' | 'expense', path: string) => {
      const g = engine === 'capital' ? capitalTrace
        : engine === 'returns' ? returnsTrace
          : engine === 'debt' ? debtTrace : expenseTrace;
      return g?.get(path) ?? null;
    },
    [capitalTrace, returnsTrace, debtTrace, expenseTrace],
  );
  const tracedState = useCallback(
    (engine: 'capital' | 'returns' | 'debt' | 'expense', path: string): ValueState | null =>
      traceGet(engine, path)?.state ?? null,
    [traceGet],
  );

  // Dated transaction timeline (FON-71) — refetched after a run.
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const [runToken, setRunToken] = useState(0);
  useEffect(() => {
    if (!liveMode) { setTimeline(null); return; }
    const ac = new AbortController();
    api.engines.timeline(dealId, ac.signal)
      .then(setTimeline)
      .catch(() => { /* best-effort; rail shows pending */ });
    return () => ac.abort();
  }, [dealId, liveMode, runToken]);

  // Descriptive property metadata resolved cross-document by the worker
  // (OM-first): asset name / year_built / gba_sf / labor. NOT engine output —
  // read once so the Property rows populate for live deals, and re-read after
  // a Property Name override / restore (FON-59) so `property_name_original`
  // and the resolved name stay in step with the worker.
  const [meta, setMeta] = useState<PropertyMeta>(EMPTY_META);
  const [metaToken, setMetaToken] = useState(0);
  useEffect(() => {
    if (!liveMode) { setMeta(EMPTY_META); return; }
    const ac = new AbortController();
    api.market.overview(dealId, ac.signal)
      .then((d) => {
        const o = (d ?? {}) as MarketOverviewResult;
        setMeta({
          name: o.property_name?.trim() || null,
          nameOriginal: o.property_name_original?.value ? o.property_name_original : null,
          nameSource: o.property_name_source ?? null,
          year_built: o.year_built ?? null, gba_sf: o.gba_sf ?? null, labor: o.labor_type ?? null,
          property_type: o.property_type?.trim() || null,
          trailingOcc: o.trailing_12_occupancy ?? null, trailingAdr: o.trailing_12_adr ?? null,
          trailingBasis: o.trailing_12_basis === 'str_ttm' || o.trailing_12_basis === 'monthly_average' ? o.trailing_12_basis : null,
          trailingBasisLabel: typeof o.trailing_12_basis_label === 'string' && o.trailing_12_basis_label.trim() ? o.trailing_12_basis_label.trim() : null,
          // Review 8 (important A): a failed STR read is not an answer — no
          // reason, no short-history count; the row keeps its plain dash.
          trailingMonths:
            o.trailing_12_read_failed !== true && typeof o.trailing_12_months === 'number' && Number.isFinite(o.trailing_12_months)
              ? o.trailing_12_months
              : null,
          trailingRowsOnFile:
            o.trailing_12_read_failed !== true && typeof o.trailing_12_rows_on_file === 'number' && Number.isFinite(o.trailing_12_rows_on_file)
              ? o.trailing_12_rows_on_file
              : null,
          trailingAnswered: Object.prototype.hasOwnProperty.call(o, 'trailing_12_basis') && o.trailing_12_read_failed !== true,
        });
      })
      .catch(() => { /* best-effort */ });
    return () => ac.abort();
  }, [dealId, liveMode, metaToken]);

  // ─── Investment Profile persistence + debounced re-run ─────────────────
  // Memoised on the deal row's own object so the save callbacks below keep a
  // stable identity between renders that did not change the overrides.
  const dealFieldOverrides = deal?.field_overrides;
  const overrides = useMemo(
    () => (dealFieldOverrides ?? {}) as Record<string, unknown>,
    [dealFieldOverrides],
  );
  const fullRun = useEngineRun(liveMode ? dealId : '', 'returns', { runMode: 'all' });
  const rerunRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (rerunRef.current) clearTimeout(rerunRef.current); }, []);
  const scheduleRun = useCallback(() => {
    if (!liveMode) return;
    if (rerunRef.current) clearTimeout(rerunRef.current);
    rerunRef.current = setTimeout(() => { void fullRun.run().then(() => setRunToken(Date.now())); }, 1400);
  }, [liveMode, fullRun]);

  // Resolves `true` when the PATCH landed, `false` when it was refused (demo
  // deal, worker error) — callers that guard against a double-save (the
  // reopening-date field) use it to release their guard on a refusal.
  const persist = useCallback(
    async (patch: Parameters<typeof api.deals.update>[1], msg = 'Saved — re-running the model…'): Promise<boolean> => {
      if (!liveMode) { toast('This sample deal is read-only.', { type: 'info' }); return false; }
      try {
        await api.deals.update(dealId, patch);
        toast(msg, { type: 'success' });
        void refreshDeal?.();
        scheduleRun();
        return true;
      } catch (err) {

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
        return false;
      }
    },
    [dealId, liveMode, toast, refreshDeal, scheduleRun],
  );

  // ─── FON-107 — a tier the analyst chooses carries a justification ───
  // The select (or "Use <scale>" on the suggestion, prefilled and editable, the
  // Apply benchmark pattern) holds the choice here until it has a note. Back to
  // Default is a return to source: no note, saved at once.
  const [positioningDraft, setPositioningDraft] = useState<{ value: string; note: string; noteMissing?: boolean } | null>(null);
  const savePositioning = useCallback(async () => {
    if (!positioningDraft) return;
    const why = positioningDraft.note.trim();
    if (!why) { setPositioningDraft((d) => (d ? { ...d, noteMissing: true } : d)); return; }
    const ok = await persist({ positioning: positioningDraft.value, positioning_note: why });
    if (ok) setPositioningDraft(null);
  }, [positioningDraft, persist]);

  // ─── Review I-5 — no Year-1 occupancy / ADR basis ───
  // The worker refuses the revenue chain (no T-12, no STR or market benchmark,
  // no analyst rate); Overview prints its sentence and takes the rates — the
  // purchase-price pattern: one editor (`RevenueBasisEntry`, shared with the
  // Future P&L), saved as noted analyst overrides, then the run.
  const toplineStatus = useToplineStatus();
  const basisRefusal = revenueBasisRefusal(toplineStatus, outputs?.failures ?? null);
  const saveRevenueBasis = useCallback(
    async (patch: Record<string, unknown>, note: string): Promise<boolean> => {
      let next: Record<string, unknown>;
      try {
        next = applyOverridePatch(overrides, patch, note);
      } catch (e) {
        toast(e instanceof Error ? e.message : NOTE_REQUIRED_MESSAGE, { type: 'error' });
        return false;
      }
      return persist({ field_overrides: next }, 'Year-1 occupancy and ADR saved — re-running the model…');
    },
    [overrides, persist, toast],
  );

  // ─── FON-68 — return targets (benchmark + pricing hurdles; no re-run) ───
  const persistTarget = useCallback(
    async (patch: { target_irr?: number | null; target_moic?: number | null }) => {
      if (!liveMode) { toast('This sample deal is read-only.', { type: 'info' }); return; }
      try {
        await api.deals.update(dealId, patch);
        toast('Target saved — benchmark and pricing hurdle only; the model is unchanged', { type: 'success' });
        void refreshDeal?.();
      } catch (err) {

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
      }
    },
    [dealId, liveMode, toast, refreshDeal],
  );

  // ─── Sam #6 — Market / Submarket (descriptive deal columns; no re-run) ───
  const persistMarket = useCallback(
    async (patch: MarketSubmarketPatch): Promise<boolean> => {
      if (!liveMode) { toast('This sample deal is read-only.', { type: 'info' }); return false; }
      try {
        await api.deals.update(dealId, patch);
        toast('Market saved — descriptive only; the model is unchanged', { type: 'success' });
        void refreshDeal?.();
        return true;
      } catch (err) {

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
        return false;
      }
    },
    [dealId, liveMode, toast, refreshDeal],
  );

  // ─── R-049 — the return-profile PRESET fills Target LIRR (one control) ───
  // Choosing Core / Value Add / Opportunistic writes the preset tag
  // (`return_profile`) AND the band's midpoint (floor for an open band) as
  // `target_irr` in one PATCH — an explicit analyst action, never a silent
  // default. The analyst then edits the number freely. `return_profile` feeds
  // no engine (it only picks the Overview section set), so no re-run.
  const persistPreset = useCallback(
    async (profileId: string) => {
      if (!liveMode) { toast('This sample deal is read-only.', { type: 'info' }); return; }
      const sug = suggestedTarget(returnProfiles.find((p) => p.id === profileId)?.target);
      const patch: { return_profile: string; target_irr?: number } = { return_profile: profileId };
      if (sug) patch.target_irr = sug.pct / 100;
      try {
        await api.deals.update(dealId, patch);
        toast('Target LIRR preset applied — edit the number if needed; the model is unchanged', { type: 'success' });
        void refreshDeal?.();
      } catch (err) {

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
      }
    },
    [dealId, liveMode, toast, refreshDeal],
  );

  // ─── R-050 — Target Stabilized Yield on Cost (field_overrides target) ───
  // A stated objective stored as `field_overrides.target_stabilized_yoc`
  // (note-exempt on both sides — `overrideNote.ts` / worker `_NOTE_EXEMPT_KEYS`).
  // No engine reads it; clearing deletes the key. No re-run.
  const persistYocTarget = useCallback(
    async (v: number | null) => {
      if (!liveMode) { toast('This sample deal is read-only.', { type: 'info' }); return; }
      const { [TARGET_YOC_KEY]: _prev, ...rest } = overrides;
      const next = v == null ? rest : { ...rest, [TARGET_YOC_KEY]: overrideEnvelope(TARGET_YOC_KEY, v, '') };
      try {
        await api.deals.update(dealId, { field_overrides: next });
        toast('Target saved — benchmark only; the model is unchanged', { type: 'success' });
        void refreshDeal?.();
      } catch (err) {

        toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
      }
    },
    [dealId, liveMode, toast, refreshDeal, overrides],
  );

  // ─── FON-59 — per-row analyst override + Project Name rename ───────────
  // Property Name writes `field_overrides[row.overridePath] = { value, note }`
  // through the canonical PATCH path; the worker reads it back as
  // `property_name` and keeps the extracted value in `property_name_original`
  // so Restore (delete the key) brings it back. Project Name writes the deal
  // column (`deals.name`) and never touches field_overrides. Neither re-runs
  // the model — names feed no engine — but both refresh the deal so the page
  // header / rows update.
  const [editing, setEditing] = useState<{ rowId: string; draft: string } | null>(null);
  const [saving, setSaving] = useState(false);
  // Per-section "Show fields not in documents" toggle (optional empty rows fold away).
  const [expandedSections, setExpandedSections] = useState<Record<string, boolean>>({});
  const saveFailed = useCallback((err: unknown) => {

    toast(`Save failed — ${workerErrorMessage(err)}`, { type: 'error' });
  }, [toast]);
  const saveOverride = useCallback(async (row: RowDef, draft: string) => {
    if (!row.overridePath) return;
    if (!liveMode) { toast('This sample deal is read-only.', { type: 'info' }); return; }
    const value = draft.trim();
    if (!value) { toast(`Enter a ${row.label.toLowerCase()}`, { type: 'error' }); return; }
    // FON-63 — opening a field to inspect it must never mint an override.
    // Re-saving the value already on screen writes nothing, so the row keeps
    // reporting the source it actually came from.
    if (isNoOpEdit(value, row.value === '\u2014' ? null : row.value, 'text')) {
      setEditing(null);
      toast(NO_OP_EDIT_MESSAGE, { type: 'info' });
      return;
    }
    setSaving(true);
    try {
      // FON-74 — the popover's `Note` line is a place for the ANALYST's reason.
      // It used to be filled with `Analyst override — Overview · <label>`:
      // software prose sitting where a justification belongs, which is exactly
      // the inversion the founder's rule exists to prevent. Property Name is a
      // name, not a number an engine runs on (`requiresNote` says so), so no
      // justification is demanded — but a blank note, never an invented one.
      await api.deals.update(dealId, {
        field_overrides: { ...overrides, [row.overridePath]: overrideEnvelope(row.overridePath, value, '') },
      });
      toast(`${row.label} overridden — the extracted value is kept so you can restore it`, { type: 'success' });
      setEditing(null);
      void refreshDeal?.();
      setMetaToken(Date.now());
    } catch (err) {
      saveFailed(err);
    } finally {
      setSaving(false);
    }
  }, [dealId, liveMode, overrides, toast, refreshDeal, saveFailed]);
  const restoreOverride = useCallback(async (row: RowDef) => {
    if (!row.overridePath) return;
    if (!liveMode) { toast('This sample deal is read-only.', { type: 'info' }); return; }
    const { [row.overridePath]: _drop, ...rest } = overrides;
    setSaving(true);
    try {
      await api.deals.update(dealId, { field_overrides: rest });
      toast(row.original ? `${row.label} restored to the sourced value` : `${row.label} override cleared`, { type: 'success' });
      setEditing(null);
      void refreshDeal?.();
      setMetaToken(Date.now());
    } catch (err) {
      saveFailed(err);
    } finally {
      setSaving(false);
    }
  }, [dealId, liveMode, overrides, toast, refreshDeal, saveFailed]);
  const renameProject = useCallback(async (draft: string) => {
    if (!liveMode) { toast('This sample deal is read-only.', { type: 'info' }); return; }
    const name = draft.trim();
    if (!name) { toast('Enter a project name', { type: 'error' }); return; }
    // FON-63 — the same guard on the deal column: an unchanged name is not an edit.
    if (isNoOpEdit(name, deal?.name ?? null, 'text')) {
      setEditing(null);
      toast(NO_OP_EDIT_MESSAGE, { type: 'info' });
      return;
    }
    setSaving(true);
    try {
      await api.deals.update(dealId, { name });
      toast('Project name updated', { type: 'success' });
      setEditing(null);
      void refreshDeal?.();
    } catch (err) {
      saveFailed(err);
    } finally {
      setSaving(false);
    }
  }, [dealId, liveMode, toast, refreshDeal, saveFailed, deal?.name]);

  // ─── UI state ──────────────────────────────────────────────────────────
  const [reviewOnly, setReviewOnly] = useState(false);
  const [pendingDealType, setPendingDealType] = useState<DealTypeId | null>(null);
  const [popover, setPopover] = useState<{ row: RowDef; top: number; left: number; caretRight: number } | null>(null);

  // ─── Deal configuration ────────────────────────────────────────────────
  const dealType: DealTypeId = normalizeDealType(deal?.deal_type);
  const returnProfileId = deal?.return_profile ?? 'value-add';
  const positioningId = deal?.positioning ?? 'default';
  const brand = deal?.brand ?? '';
  // FON-59 / R-048 (Sam's decision 4) — the analyst's PROPOSED brand, kept
  // apart from `brand` (the EXISTING flag). Never written by a document.
  const proposedBrand = deal?.proposed_brand?.trim() ?? '';
  // FON-100 — Core Plus keeps the value-add section set (it carries a light
  // capital / operational thesis, so Renovation and Stabilization still apply).
  const cfg: Cfg = isDevelopmentLike(dealType) ? 'dev' : (returnProfileId === 'core' ? 'core' : 'va');
  const keys = (deal?.keys && deal.keys > 0) ? deal.keys : undefined;
  const isDev = cfg === 'dev';

  // ─── Engine reads (no fixtures — '—' until the engine emits) ────────────
  const has = (v: number | undefined): v is number => v != null && Number.isFinite(v);
  const cap = (...p: string[]): number | undefined => getEngineField<number>(outputs, 'capital', ...p);
  const ret = (...p: string[]): number | undefined => getEngineField<number>(outputs, 'returns', ...p);
  const dbt = (...p: string[]): number | undefined => getEngineField<number>(outputs, 'debt', ...p);

  const capUses = getEngineField<Array<{ label?: string; amount?: number }>>(outputs, 'capital', 'uses') ?? [];
  const findUse = (re: RegExp): number | undefined => {
    const row = capUses.find((u) => re.test(String(u?.label ?? '')));
    return typeof row?.amount === 'number' ? row.amount : undefined;
  };

  const expYears = getEngineField<Array<{ noi?: number; noi_institutional?: number }>>(outputs, 'expense', 'years');
  const y1Noi = expYears && expYears.length > 0 ? (expYears[0].noi_institutional ?? expYears[0].noi) : undefined;

  // FON-41 / FON-59 #3 — THE stabilized year. One block published by the
  // expense engine (apps/worker/app/engines/stabilization.py), read here for
  // every Stabilization row, the Yield on Cost and the KPI tile, so all of
  // them reconcile to the same projection year. Absent (a run that predates
  // the block, or a projection with no resolvable year) every one of them
  // stays the reasoned dash it was — never a zero, never the exit reversion.
  const stab: StabilizedYearBlock | null = stabilizedYearBlock(
    getEngineField<unknown>(outputs, 'expense'),
  );
  // The deal-year span of the stabilized model year ("Oct 2027–Sep 2028"),
  // when the deal carries an acquisition close date (FON-41 #2, FON-121). No
  // close date → no span, ever.
  const projectionDealYears = asDealYears(getEngineField<unknown>(outputs, 'revenue', 'projection_deal_years'));
  const stabCalendarYear = stab
    ? dealYearLabel(projectionDealYears, stab.stabilized_year_index + 1) ?? undefined
    : undefined;
  // "Year 3 after close (default)" / "Year N (your override)" / clamped.
  const stabYearLabel = stabilizationYearLabel(stab);

  const wPurchase = cap('purchase_price');
  const wPricePerKey = cap('price_per_key');
  const wTotalCapital = cap('total_capital_usd') ?? cap('total_capital');
  const wEquity = cap('equity_amount');
  const wDebtAmount = cap('debt_amount');
  const wLtv = cap('ltv');
  // LTC on ALL debt the deal is funded with (senior + priced junior) — the
  // same basis as the Debt tab's LTC.
  const wLtc = cap('ltc');
  // Any priced junior tranche (PACE) funded at close, its own row.
  const wJuniorDebt = cap('junior_debt_amount');
  // LTV on all debt — the debt stack's (the Debt tab's) figure.
  const wLtvAll = dbt('debt_stack', 'ltv');
  // The Acquisition Loan row is the SENIOR (capital's source line); the debt
  // engine's loan_amount is the whole stack, so it is only a fallback.
  const wLoanAmount = wDebtAmount ?? dbt('loan_amount');
  const wInterestRate = dbt('interest_rate');
  // FON-118 — every returns figure comes through the ONE reader
  // (`lib/engines/returns.ts`): the headline is the selected row of the exit
  // schedule, sentinels are withheld, and nothing here derives a return.
  const returnsHead = headlineReturns(getEngineField<unknown>(outputs, 'returns'));
  const wExitCap = returnsHead.exitCapRate ?? undefined;
  const wTerminalNoi = returnsHead.terminalNoi ?? undefined;
  // FON-44 (R-059) — the basis + period the reversion NOI was taken on. Older
  // runs carry neither → the row keeps today's forward-12 wording.
  const wExitNoiBasis = returnsHead.exitNoiBasis ?? undefined;
  const wExitNoiPeriodLabel = returnsHead.exitNoiPeriodLabel ?? undefined;
  const wGrossSale = returnsHead.grossSalePrice ?? undefined;
  const wSellingCosts = returnsHead.sellingCosts ?? undefined;
  const wHoldYears = returnsHead.holdYears ?? undefined;
  const wLeveredIrr = returnsHead.leveredIrr ?? undefined;
  // FON-59 R-052 — the asset return before debt. Testers are told not to
  // upload debt, so this is the figure they can hold steady across runs.
  const wUnleveredIrr = returnsHead.unleveredIrr ?? undefined;

  // Derived (all engine-sourced or engine-arithmetic — never fabricated).
  const purchase = wPurchase ?? findUse(/purchase/i);
  // W5 "price" — the price on screen (the analyst's saved entry first, then
  // the engine's, then what the loader resolves: deal record / OM asking
  // price) and the Entry Cap Rate calculated FROM it.
  const priceInput = resolvePurchasePrice({ overrides, enginePrice: purchase, resolved: priceSource });
  // FON-122 (Sam, 2026-11-23) — the entry NOI is Year 1 with no closure and no
  // displacement (the engine's `run_rate_noi_at_entry`), preferred whenever the
  // run published it; an older run's open hotel falls back to its Year 1.
  const atEntry = closedAtEntry(
    getEngineField<number>(outputs, 'revenue', 'closed_months'),
    getEngineField<number>(outputs, 'expense', 'run_rate_noi_at_entry'),
    priceInput.value,
    getEngineField<string>(outputs, 'expense', 't12_period_end'),
    getEngineField<number>(outputs, 'expense', 't12_months_before_close'),
    y1Noi,
    // Fix 2026-11-28 — the engine's stamp: the basis is read from it, never
    // from `run_rate_noi_at_entry` being present (an earlier run's figure).
    getEngineField<string>(outputs, 'expense', 'run_rate_noi_basis'),
  );
  const entryCapCalc = entryCapRate(atEntry.entryNoi ?? y1Noi, priceInput.value, outputs?.engines?.expense);
  // FON-122 — "n/a, …" when a closed-at-purchase hotel has no cap to print.
  const { na: capNa } = atEntry;
  // The capital engine publishes no entry cap rate: it is always this
  // derivation, so it can never disagree with the price on screen.
  const entryCap = atEntry.closed ? atEntry.cap : entryCapCalc.value;
  // Review 2026-11-27 (nit 4) / fix 2026-11-28 — every line that names the
  // entry NOI says which figure it is (`atEntry.entryBasis`): the basis for a
  // stamped entry NOI only; "projected" when the run published none; "earlier
  // run" when it published one WITHOUT the stamp. None claims the T-12-index
  // basis for a figure that was not stamped with it.
  // FON-122 — the in-place cap beside it: the T-12's own NOI before reserve ÷ price.
  const t12Ebitda = getEngineField<number>(outputs, 'expense', 't12_ebitda');
  const inPlace = inPlaceCap(t12Ebitda, priceInput.value);
  // Price / Key follows the same price on screen, so a just-saved price moves
  // it with the Entry Cap Rate rather than leaving it on the last run's price.
  const pricePerKey = has(priceInput.value) && has(keys)
    ? priceInput.value / keys
    : wPricePerKey;
  const closing = findUse(/closing/i);
  const totalCapital = wTotalCapital;
  const totalPerKey = has(totalCapital) && has(keys) ? totalCapital / keys : undefined;
  const loan = wLoanAmount;
  const juniorDebt = has(wJuniorDebt) && wJuniorDebt > 0 ? wJuniorDebt : 0;
  const equity = wEquity ?? (has(totalCapital) && has(loan) ? totalCapital - loan - juniorDebt : undefined);
  const ltv = wLtv ?? (has(loan) && has(purchase) && purchase > 0 ? loan / purchase : undefined);
  const ltc = wLtc ?? (has(loan) && has(totalCapital) && totalCapital > 0 ? (loan + juniorDebt) / totalCapital : undefined);
  // FON-63 / FON-59 — Financing Costs IS the senior loan origination fee: one
  // number owned by the Debt tab, charged by the capital engine as a Sources &
  // Uses line. Read the engine field first (the authoritative scalar), then the
  // S&U row by label so a run persisted before the rename still resolves. No
  // fallback beyond that — an absent value renders '—', never a fabricated one.
  const financingCosts =
    getEngineField<number>(outputs, 'capital', 'senior_loan_fee_usd') ??
    findUse(/origination fee|financ|loan cost|loan fee|lender/i);
  const renoBudget = findUse(/renovat|pip/i);
  const hasReno = has(renoBudget) && renoBudget > 0;
  // Hard / soft / professional-fee split — read straight from the capital
  // engine's renovation_breakdown (defaults 75/15/10), never re-derived here.
  // Absent (no renovation budget → breakdown is null) renders '—' via money().
  const renoBreakdown = getEngineField<{ hard?: number; soft?: number; fees?: number }>(outputs, 'capital', 'renovation_breakdown');
  const renoHard = renoBreakdown?.hard;
  const renoSoft = renoBreakdown?.soft;
  const renoProf = renoBreakdown?.fees;
  const terminalNoi = wTerminalNoi;
  const exitCap = wExitCap;
  const grossExit = wGrossSale;
  const exitPerKey = has(grossExit) && has(keys) ? grossExit / keys : undefined;
  const sellingCosts = wSellingCosts;
  const holdYears = wHoldYears;
  const leveredIrr = wLeveredIrr;
  const unleveredIrr = wUnleveredIrr;
  // Development-specific budget lines (read by label where the engine emits them).
  const landPrice = findUse(/land/i);
  const hardCosts = findUse(/hard/i);
  const softCosts = findUse(/soft/i);
  const ffe = findUse(/ff&?e|ffe/i);
  const profFees = findUse(/profession/i);
  const contingency = findUse(/contingen/i);

  // The stabilized figures, ALL off `stab.stabilized_year_index`. Each is
  // undefined (→ '—') rather than 0 when the block did not publish it.
  // FON-82 (Sam, 2026-11-11): Stabilized NOI — and the margin and yield on
  // cost built on it — is the stabilized year's Cash NOI AFTER the FF&E
  // reserve, the same basis as the exit NOI and how a lender reads it.
  const stabNoi = has(stab?.stabilized_cash_noi ?? undefined)
    ? (stab!.stabilized_cash_noi as number)
    : undefined;
  const stabMargin = stabilizedCashNoiMargin(stab) ?? undefined;
  const stabRevPar =
    has(stab?.stabilized_occupancy ?? undefined) && has(stab?.stabilized_adr ?? undefined)
      ? (stab!.stabilized_occupancy as number) * (stab!.stabilized_adr as number)
      : undefined;

  // Formatting helpers (mirror the canonical money / mm / pct).
  const money = (v: number | undefined): string => (has(v) ? fmtCurrency(v) : '—');
  const mm = (v: number | undefined): string => (has(v) ? fmtMillions(v, 2) : '—');
  const pctv = (v: number | undefined, d = 2): string => (has(v) ? fmtPct(v, d) : '—');
  const perKey = (v: number | undefined): string => (has(v) && has(keys) ? fmtCurrency(v / keys) : '—');
  // Yield on Cost — the stabilized year's Cash NOI (after the FF&E reserve)
  // over total development cost. Same numerator as the Stabilized NOI row;
  // undefined until both exist.
  const yieldOnCost =
    has(stabNoi) && has(totalCapital) && totalCapital > 0 ? stabNoi / totalCapital : undefined;

  // ─── Row factory (resolves provenance state + review flag) ─────────────
  const mk = (r: Omit<RowDef, 'state'> & { state?: ValueState }): RowDef => {
    const state = r.trace ? (tracedState(r.trace.engine, r.trace.path) ?? kindToState(r.kind)) : (r.state ?? kindToState(r.kind));
    return { ...r, state };
  };
  const doc = (id: string, label: string, value: string, docName?: string, docPage?: string, extra?: Partial<RowDef>): RowDef =>
    mk({ id, label, kind: 'doc', value, docName, docPage, ...extra });
  // `extra` carries the sub-tab: `{ linkSub: 'projections' }` → the popover's
  // "Open module →" routes to ?tab=pl&sub=projections (FON-59 #4).
  const lnk = (id: string, label: string, value: string, linkLabel: string, linkTab: string, extra?: Partial<RowDef>): RowDef =>
    mk({ id, label, kind: 'linked', value, linkLabel, linkTab, ...extra });
  const cal = (id: string, label: string, value: string, extra?: Partial<RowDef>): RowDef =>
    mk({ id, label, kind: 'calc', value, ...extra });
  const awa = (id: string, label: string, extra?: Partial<RowDef>): RowDef =>
    mk({ id, label, kind: 'awaiting', value: '—', ...extra });

  // ─── Deal-type-aware section set ───────────────────────────────────────
  const sections: SectionSpec[] = useMemo(() => {
    // FON-59 — Project Name (the analyst's confidential deal identifier,
    // deals.name) sits directly above Property Name (the asset as named in
    // the OM). Stored independently, displayed distinctly; editing one never
    // touches the other. Property Name NEVER falls back to the project name —
    // it reads '—' until the OM is extracted (or the analyst overrides it).
    const identityRows = (): RowDef[] => {
      // Overridden when the deal carries the key (immediate after a save) OR
      // the worker resolved the name from an override (authoritative read-back).
      const nameOverride = overrideText(overrides, PROPERTY_NAME_OVERRIDE_PATH);
      const overridden = nameOverride != null || (meta.nameSource === 'analyst_override' && meta.name != null);
      const propertyName = nameOverride ?? meta.name ?? null;
      const original = meta.nameOriginal;
      const docName = original?.doc_name?.trim() || 'Offering Memorandum';
      const docPage = original?.page != null ? `p. ${original.page}` : undefined;
      return [
        mk({
          id: 'projName', label: 'Project Name', kind: 'input', state: 'assumption',
          value: deal?.name?.trim() || '—', dealField: 'name', where: 'Analyst input',
          sub: 'Your confidential identifier for this deal (e.g. "Project Unicorn"). Never overwritten by document extraction; renaming it never changes the Property Name.',
        }),
        mk({
          id: 'pName', label: 'Property Name',
          kind: propertyName ? 'doc' : 'awaiting',
          state: overridden ? 'assumption' : propertyName ? 'document_sourced' : 'awaiting_data',
          value: propertyName ?? '—',
          docName, docPage,
          where: overridden ? 'Analyst override' : propertyName ? [docName, docPage].filter(Boolean).join(' · ') : 'Awaiting the Offering Memorandum',
          sub: 'The asset as named in the offering documents — distinct from the Project Name. Overriding keeps the extracted value so you can restore it.',
          overridePath: PROPERTY_NAME_OVERRIDE_PATH,
          overridden,
          original: original ? { value: original.value, docName: original.doc_name, page: original.page } : undefined,
        }),
      ];
    };

    // FON-115 (Sam QA 2026-10-28) — the row shows the SAME property type the
    // header does: the deal's taxonomy value (`deals.service`, filled from the
    // OM and normalised — Full-Service / Select-Service / Limited-Service /
    // Extended-Stay / Resort). The OM's own phrase ("Boutique Lifestyle
    // Full-Service") is kept as the explanation, so the page never shows two
    // different property types. With no taxonomy value the OM phrase stands
    // alone, labelled as the OM's description. Never a positioning tier.
    const omPhrase = meta.property_type?.trim() || null;
    const taxonomyType = deal?.service?.trim() || null;
    const propertyType = taxonomyType ?? omPhrase;
    const propertyTypeRow = (): RowDef =>
      doc('pType', 'Property Type', propertyType ?? '—', 'Offering Memorandum', 'Property Overview', {
        sub:
          taxonomyType && omPhrase && omPhrase.toLowerCase() !== taxonomyType.toLowerCase()
            ? `Filed as ${taxonomyType} from the Offering Memorandum, which describes the asset as "${omPhrase}".`
            : taxonomyType
              ? 'The property type, read from the Offering Memorandum (Full-Service, Select-Service, Limited-Service, Extended-Stay or Resort).'
              : 'The asset classification as the offering documents describe it; no property type has been filed for this deal yet.',
      });
    // Floors: a structural dash — no floors / stories field exists in the
    // extraction catalog, so the row says so on hover instead of looking broken.
    const floorsRow = (): RowDef =>
      awa('pFloors', isDev ? 'Planned Floors' : 'Floors', { reason: 'no_source', reasonDetail: FLOORS_NOT_IN_OM });

    // FON-59 / R-048 — Existing brand (deals.brand: typed at creation, or
    // filled from the OM only when blank) and Proposed brand
    // (deals.proposed_brand: the analyst's, never touched by a document).
    // Read-only here: the Property rows have no inline editor for brand.
    const READ_ONLY_BRAND = 'Read-only on the Overview.';
    const brandRows = (): RowDef[] => [
      brand.trim()
        ? doc('pBrand', 'Existing brand', brand.trim(), 'Offering Memorandum', 'Property Overview', {
            where: 'Analyst input at deal creation, or the Offering Memorandum (fills a blank only)',
            sub: `The flag the hotel carries today. A document only fills it when blank — it never overwrites one. ${READ_ONLY_BRAND}`,
          })
        : awa('pBrand', 'Existing brand', { reason: 'no_source', reasonDetail: EXISTING_BRAND_NOT_SET }),
      proposedBrand
        ? mk({
            id: 'pProposedBrand', label: 'Proposed brand', kind: 'input', state: 'assumption',
            value: proposedBrand, where: 'Analyst input',
            sub: `The brand you propose for the asset. Optional; never set or changed by a document. ${READ_ONLY_BRAND}`,
          })
        : awa('pProposedBrand', 'Proposed brand', { reason: 'awaiting_analyst', reasonDetail: PROPOSED_BRAND_NONE }),
      // R-025 — the intended operating model captured at New Project
      // (deals.operating_model). Analyst input; descriptive only.
      operatingModelLabel(deal?.operating_model)
        ? mk({
            id: 'pOperatingModel', label: 'Operating Model', kind: 'input', state: 'assumption',
            value: operatingModelLabel(deal?.operating_model) as string, where: 'Analyst input at deal creation',
            sub: `How the hotel will be run under the business plan. It informs, but does not change, the model's management fee. ${READ_ONLY_BRAND}`,
          })
        : awa('pOperatingModel', 'Operating Model', { reason: 'awaiting_analyst', reasonDetail: OPERATING_MODEL_NONE }),
    ];

    // R-055 — Management Fee / Franchise Fee are NOT Property facts; they
    // stay in the P&L (Financials) and the model, off this summary.
    const propertyRows = (): RowDef[] => [
      ...identityRows(),
      propertyTypeRow(),
      doc('pLoc', 'Location', deal?.city ?? '—', 'Offering Memorandum', 'Location'),
      doc('pYear', 'Year Built', meta.year_built != null ? String(Math.round(meta.year_built)) : '—', 'Offering Memorandum', 'Property History'),
      doc('pKeys', isDev ? 'Planned Keys' : 'Keys', keys != null ? String(keys) : '—', 'Offering Memorandum', 'Hotel Program', { reasonKey: 'keys' }),
      floorsRow(),
      doc('pSF', isDev ? 'Planned SF' : 'Total SF', meta.gba_sf != null ? `${Math.round(meta.gba_sf).toLocaleString('en-US')} SF` : '—', 'Offering Memorandum', 'Building Summary'),
      awa('pTitle', 'Title / Ownership'),
      doc('pLabor', 'Labor / Union Status', meta.labor ?? '—', 'Offering Memorandum', 'Operations'),
      // Canonical Overview v3 — single combined trailing-12 occupancy / ADR row,
      // sourced from the STR report (Financials → Historicals). '—' when the
      // deal has no STR source on file. QA round 5: the basis the worker
      // resolved (the report's stated TTM line, else the monthly mean) prints
      // under the label — the same line Index Analysis reads.
      // Review E: each metric prints on its own — a half-stated STR TTM line
      // shows the stated metric and a dash for the other, as Index Analysis does.
      lnk('opsTrail', 'Trailing-12 Occupancy / ADR',
        (meta.trailingOcc != null && Number.isFinite(meta.trailingOcc)) || (meta.trailingAdr != null && Number.isFinite(meta.trailingAdr))
          ? `${meta.trailingOcc != null && Number.isFinite(meta.trailingOcc) ? fmtPct(meta.trailingOcc, 1) : '—'} / ${meta.trailingAdr != null && Number.isFinite(meta.trailingAdr) ? fmtCurrency(meta.trailingAdr) : '—'}`
          : '—',
        '→ Historical P&L', 'pl',
        meta.trailingBasis
          ? {
              // Review 11 (nit D): the worker's wording first; the local copy only for an older worker.
              labelSub: meta.trailingBasisLabel ?? TRAILING_12_BASIS_LABEL[meta.trailingBasis],
              // Review 6 (nit C): a half-stated STR TTM line names the metric it lacks.
              sub:
                meta.trailingBasis === 'str_ttm' && (meta.trailingOcc == null) !== (meta.trailingAdr == null)
                  ? trailing12HalfStatedNote(meta.trailingOcc == null ? 'occupancy' : 'adr')
                  : meta.trailingBasisLabel ?? TRAILING_12_BASIS_LABEL[meta.trailingBasis],
            }
          // Review 4: no figure because the STR history is shorter than twelve months — say how short.
          : meta.trailingOcc == null && meta.trailingAdr == null && meta.trailingMonths != null && meta.trailingMonths < 12
            // Review 5 (nit D): the dash carries a reason too, so the row's Refused
            // tooltip prints like the Floors row — `short_history` + the count sentence.
            ? {
                labelSub: trailing12ShortHistoryLabel(meta.trailingMonths, meta.trailingRowsOnFile),
                sub: trailing12ShortHistoryLabel(meta.trailingMonths, meta.trailingRowsOnFile),
                reason: 'short_history',
                reasonDetail: trailing12ShortHistoryLabel(meta.trailingMonths, meta.trailingRowsOnFile),
              }
            // Review 6 (nit C): no STR source at all — a reasoned dash like the Floors row.
            // Review 7 (important B): only when the worker ANSWERED with a null basis;
            // a pending / failed fetch, mock mode or an older worker keep the plain dash.
            : meta.trailingAnswered && meta.trailingOcc == null && meta.trailingAdr == null
              ? { reason: 'no_source', reasonDetail: TRAILING_12_NO_STR_SOURCE }
              : undefined),
      ...brandRows(),
      lnk('positioning', 'Positioning', positioningTiers.find((p) => p.id === positioningId)?.label ?? '—', '→ Investment Profile', ''),
    ];

    const entryRows = (): RowDef[] => [
      // FON-44 — the headline NOI says what it is: after property tax and
      // insurance, before the FF&E reserve (the full definition is in Methodology).
      // FON-44 / FON-82 — the definition sits under the label in plain sight
      // (`labelSub`) as well as in the popover (`sub`).
      // FON-122 (Sam, 2026-11-23) — the entry NOI is Year 1 with no closure and
      // no displacement; the popover states that basis.
      // Review 2026-11-27 (nit 4) — on a projected fallback the popover says
      // what the figure is and asks for a re-run instead of claiming the basis.
      lnk('entryNOI', 'Run-Rate / Entry NOI (before FF&E reserve)', has(atEntry.entryNoi) ? money(atEntry.entryNoi) : atEntry.closed ? NOT_YET_OPEN : money(y1Noi), '→ P&L', 'pl', { linkSub: 'historicals', sub: `${entryNoiRowNote(atEntry, NOI_BEFORE_RESERVE_DEFINITION, '. ')}.`, labelSub: NOI_BEFORE_RESERVE_DEFINITION }),
      // W5 "price" — one-way dependency: the Purchase Price is an INPUT
      // (editable here and on CAPEX, one shared editor + save path) and the
      // Entry Cap Rate is calculated from it. A missing input is a reasoned dash.
      // Review 2026-11-27 — the popover states the basis ONCE: the formula is
      // the bare "Entry NOI ÷ Purchase Price", the label-sub the brief
      // "Entry NOI ÷ price", and the sub one statement (the basis sentence
      // lives on the Entry NOI row above). A cap on the projected Year 1 (no
      // entry NOI on the run) says so instead of claiming the basis — on the
      // label-sub and the input's name too (nit 4), not only in the popover.
      // QA round 6 (Sam, 2026-12-11; review F42) — ONE name: the row is called what the KPI tile,
      // the IC Memo tile, the PDF and the workbook call it (`entryCapLabel`). It used to say "Entry Cap Rate".
      cal('entryCap', entryCapLabel(atEntry), capNa ?? pctv(entryCap), {
        trace: { engine: 'capital', path: 'entry_cap_rate' }, formula: ENTRY_CAP_FORMULA,
        // Rule (b): the cap's sub — the refusal first, then the earlier-run / projected sentence, then the brief formula.
        labelSub: entryCapSub(atEntry) ?? ENTRY_CAP_SUB,
        inputs: [{ name: entryNoiInputLabel(atEntry), from: 'P&L → Historical P&L', kind: 'linked' }, { name: 'Purchase Price', from: PURCHASE_PRICE_INPUT_FROM, kind: 'input' }],
        // Review pass 8 (F51): the refusal sentences are the shared constants
        // (word for word with the worker's labels.py), never re-typed inline.
        ...(atEntry.outOfDate
          ? { sub: `${ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION} (${atEntry.outOfDate}). See Yield on Cost on Returns.` }
          : atEntry.notYetOpen
          ? { sub: `${ENTRY_CAP_NOT_YET_OPEN_DEFINITION}. See Yield on Cost on Returns.` }
          : atEntry.closed && atEntry.noPrice
          ? { sub: `${ENTRY_CAP_NO_PRICE_DEFINITION}. Enter it on the Overview or CAPEX tab.` }
          : atEntry.normalized ? { sub: `Struck ${ON_UNDISPLACED_YEAR_ONE}.` }
          : has(entryCap) ? { sub: entryCapSub(atEntry) ?? `${ENTRY_NOI_BASIS}.` }
          : { reason: entryCapCalc.reason ?? undefined, reasonDetail: entryCapCalc.detail ?? undefined }),
      }),
      // FON-122 — the in-place cap beside it: the T-12's own NOI before reserve
      // ÷ price. Nothing is derived when the basis statement states none.
      cal('inPlaceCap', IN_PLACE_CAP_LABEL, pctv(inPlace), {
        formula: 'T-12 NOI before reserve (the basis statement\'s own line) ÷ Purchase Price',
        labelSub: IN_PLACE_CAP_SUB,
        inputs: [{ name: 'T-12 NOI before reserve', from: 'P&L → Historical P&L', kind: 'doc' }, { name: 'Purchase Price', from: PURCHASE_PRICE_INPUT_FROM, kind: 'input' }],
        ...(has(inPlace)
          ? { sub: 'Buyers and lenders anchor on the in-place (T-12) cap; the entry cap above takes the displacement out of Year 1.' }
          : has(priceInput.value)
          ? { reason: 'no_source', reasonDetail: IN_PLACE_CAP_MISSING }
          : { reason: 'missing_identity_inputs', reasonDetail: 'No purchase price — enter it on the Overview or CAPEX tab.' }),
      }),
      mk({
        id: 'purchase', label: 'Purchase Price', kind: 'input', bold: true,
        value: money(priceInput.value),
        overridden: priceInput.source === 'analyst_override',
        where: priceInput.source ? sourceLabel(priceInput.source) : 'Not entered yet — an analyst input',
        sub: 'An input, not a calculation: your entry (with its note) wins over the deal record, which wins over the OM\'s stated asking price. The entry cap and Price / Key are calculated from it. Never inferred from a broker cap rate.',
        valueNode: (
          <PurchasePriceField dealId={dealId} overrides={overrides} enginePrice={purchase}
            editable={liveMode} onSaved={() => { void refreshDeal?.(); }} runner={fullRun}
            testId="overview-purchase-price" bold />
        ),
      }),
      cal('pricePerKey', 'Price / Key', money(pricePerKey), { trace: { engine: 'capital', path: 'price_per_key' }, formula: 'Purchase Price ÷ Keys', inputs: [{ name: 'Purchase Price', from: PURCHASE_PRICE_INPUT_FROM, kind: 'input' }, { name: 'Keys', from: 'OM · Hotel Program', kind: 'doc' }] }),
      lnk('acqDate', 'Acquisition Date', fmtISODate(timeline?.close_date), '→ Timeline (drives the schedule)', ''),
      awa('closingPct', 'Closing Costs %'),
      cal('closing', 'Closing Costs', money(closing), { trace: { engine: 'capital', path: 'closing_costs' }, formula: 'Purchase Price × Closing Costs %' }),
    ];

    const renovationRows = (): RowDef[] => [
      doc('renoScope', 'Renovation Scope', '—', 'PIP Scope of Work', 'Scope Summary'),
      lnk('renoPerKey', 'Renovation / Key', perKey(renoBudget), '→ CAPEX (renovation)', 'investment'),
      cal('renoHard', 'Hard Costs', money(renoHard), { formula: '75% of base renovation budget (PIP allocation)' }),
      cal('renoSoft', 'Soft Costs', money(renoSoft), { formula: '15% of base renovation budget' }),
      cal('renoProf', 'Professional Fees', money(renoProf), { formula: '10% of base renovation budget' }),
      awa('renoContPct', 'Contingency %'),
      cal('renoTotal', 'Total Renovation Budget', money(renoBudget), { bold: true, formula: 'Base renovation budget incl. contingency' }),
      cal('renoTotalPerKey', 'Total Renovation / Key', perKey(renoBudget), { formula: 'Total Renovation Budget ÷ Keys' }),
      awa('renoStart', 'Renovation Start'),
      lnk('renoDuration', 'Renovation Duration', timelineDuration(timeline, /renov/i), '→ CAPEX (schedule)', 'investment'),
    ];

    const capitalizationRows = (): RowDef[] => [
      lnk('loan', isDev ? 'Construction Loan' : 'Acquisition Loan', money(loan), '→ Financing (senior loan)', 'debt'),
      ...(juniorDebt > 0
        ? [lnk('juniorLoan', 'PACE / Junior Loan', money(juniorDebt), '→ Financing (PACE loan)', 'debt')]
        : []),
      lnk('ltv', 'Senior LTV', pctv(ltv, 1), '→ Financing (capital structure)', 'debt', { reasonKey: 'ltv' }),
      cal('ltvAll', 'LTV (all debt)', pctv(wLtvAll, 1), { formula: juniorDebt > 0 ? '(Senior Loan + PACE Loan) ÷ Purchase Price' : 'Loan ÷ Purchase Price', inputs: [{ name: 'Total Debt', from: TAB_LABEL.debt, kind: 'linked' }, { name: 'Purchase Price', from: 'Calculated', kind: 'calc' }] }),
      cal('ltc', 'LTC (all debt)', pctv(ltc, 1), { formula: juniorDebt > 0 ? '(Senior Loan + PACE Loan) ÷ Total Uses' : 'Loan ÷ Total Uses', inputs: [{ name: 'Loan', from: TAB_LABEL.debt, kind: 'linked' }, { name: 'Total Uses', from: 'Calculated', kind: 'calc' }] }),
      lnk('bench', 'Benchmark', '—', '→ Financing (loan terms)', 'debt'),
      doc('spread', 'Spread over Benchmark', '—', 'Senior Loan Term Sheet', 'Pricing'),
      cal('allIn', 'All-In Rate', pctv(wInterestRate), { trace: { engine: 'debt', path: 'interest_rate' }, formula: 'Benchmark + Spread' }),
      lnk('finCosts', 'Financing Costs', money(financingCosts), '→ Financing (senior origination fee)', 'debt'),
      cal('equity', isDev ? 'Equity Contribution' : 'Equity', money(equity), { bold: true, trace: { engine: 'capital', path: 'equity_amount' }, formula: 'Total Uses − Loan', inputs: [{ name: 'Total Uses', from: 'Calculated', kind: 'calc' }, { name: 'Loan', from: TAB_LABEL.debt, kind: 'linked' }] }),
      awa('refi', isDev ? 'Permanent Financing' : 'Planned Refinancing'),
    ];

    // ── The stabilized year, rendered from the ONE published block ──
    // Sam (FON-59 #3): "All metrics must reconcile to the same projection
    // year." Every row below reads `stab` — the same year index — or renders
    // its reasoned dash. `Renovation Impact` was removed per Sam's MVP call.
    // FON-59 R-057 — the year is Year 3 after acquisition close by default
    // (or the analyst's override, or the default clamped to a short hold);
    // the model-detected year is a hint beneath it, never the selector.
    const stabYearRow = (): RowDef =>
      stab
        ? lnk(
            'stabYear', 'Stabilization Year',
            stabCalendarYear != null
              ? `${stabYearLabel} · ${stabCalendarYear}`
              : (stabYearLabel ?? `Year ${stab.stabilized_year}`),
            '→ Future P&L', 'pl',
            {
              linkSub: 'projections',
              where: stabilizationBadge(stab) ?? undefined,
              sub: stabilizationSignalNote(stab) ?? undefined,
            },
          )
        : awa('stabYear', 'Stabilization Year', { reason: 'awaiting_analyst' });
    // FON-98 — which anchor the Year-3 default counts from, exactly as the
    // worker resolved it: "Year 3 after reopening (Mar 2027)" when the deal's
    // reopening / opening date placed on the projection, else "Year 3 after
    // close". A reopening date the worker could not use says why. The date
    // itself is edited on the Investment Profile card above.
    const stabAnchorRow = (): RowDef =>
      stab
        ? lnk(
            'stabAnchor', 'Stabilization Anchor',
            stabilizationAnchorLabel(stab) ?? '—',
            '→ Investment Profile (reopening / opening date)', '',
            {
              where: stab.anchor === 'reopening'
                ? `Reopening date on the deal record${stab.reopening_date ? ` (${fmtISODate(stab.reopening_date)})` : ''}`
                : 'Acquisition close date (no reopening / opening date on the deal)',
              sub: stabilizationAnchorFallbackNote(stab)
                ?? 'Default Year 3 of operations counts from the reopening / opening date when the deal has one, else from the acquisition close. Analyst-overridable on Future P&L.',
            },
          )
        : awa('stabAnchor', 'Stabilization Anchor', { reason: 'awaiting_analyst' });
    // The model-detected year, directly beneath — a hint, never the selector.
    // Omitted when the projection yields no detection signal.
    const stabYearRows = (): RowDef[] =>
      stab?.detected_year != null
        ? [
            stabYearRow(),
            stabAnchorRow(),
            cal('stabDetected', 'Model-detected Year', `Year ${stab.detected_year} — hint only`, {
              formula: stab.detected_signal === 'noi_plateau'
                ? 'First projected year NOI growth settles to its terminal rate'
                : 'First projected year occupancy reaches the stabilized assumption',
              sub: stabilizationDetectedHint(stab) ?? undefined,
            }),
          ]
        : [stabYearRow(), stabAnchorRow()];
    const stabOccRow = (): RowDef =>
      lnk('stabOcc', 'Stabilized Occupancy', pctv(stab?.stabilized_occupancy ?? undefined, 1),
        '→ Future P&L', 'pl',
        { reasonKey: 'starting_occupancy', linkSub: 'projections' });
    const stabAdrRow = (): RowDef =>
      lnk('stabADR', 'Stabilized ADR', money(stab?.stabilized_adr ?? undefined),
        '→ Future P&L', 'pl',
        { reasonKey: 'starting_adr', linkSub: 'projections' });
    const stabRevRow = (): RowDef =>
      lnk('stabRev', 'Stabilized Revenue', money(stab?.stabilized_revenue ?? undefined),
        '→ Future P&L', 'pl', { linkSub: 'projections' });
    // FON-59 #1 / #3 — NOT `returns.terminal_noi`: that is the reversion NOI of
    // year hold+1, a different year. FON-82: this is the stabilized year's
    // Cash NOI AFTER the FF&E reserve, straight off the block — the same
    // basis as the exit NOI, so the two differ only by year, never by basis.
    const stabNoiRow = (): RowDef =>
      stabNoi != null
        ? lnk('stabNOI', STABILIZED_NOI_LABEL, money(stabNoi),
            '→ Future P&L', 'pl',
            {
              bold: true, linkSub: 'projections',
              sub: `Cash NOI after the FF&E reserve, from projection Year ${stab?.stabilized_year}.`,
            })
        : awa('stabNOI', STABILIZED_NOI_LABEL, { bold: true, reason: 'awaiting_analyst' });
    const stabMarginRow = (): RowDef =>
      cal('stabMargin', STABILIZED_NOI_MARGIN_LABEL, pctv(stabMargin, 1), {
        formula: 'Stabilized NOI (after FF&E reserve) ÷ Stabilized Revenue',
        formulaNumbers:
          stabNoi != null && has(stab?.stabilized_revenue ?? undefined)
            ? `${fmtCurrency(stabNoi)} ÷ ${fmtCurrency(stab!.stabilized_revenue as number)}`
            : undefined,
      });

    /**
     * The banner the Stabilization section carries when the run published no
     * stabilization block.
     *
     * This is the defect from 2026-09-12: a deal whose persisted
     * `engine_outputs` predated `expense.outputs.stabilization` rendered
     * Stabilized Occupancy / ADR / Revenue / NOI / Margin as five dashes,
     * with nothing on screen saying that re-running the model fills them in.
     * The dashes were correct — Fondok will not borrow another projection
     * year — but a correct refusal the analyst cannot act on reads as a
     * broken screen, and this one cost an investigation that blamed the
     * engine. Say what to do; invent nothing.
     */
    // Sam #7 (2026-10-15) — close date is the MVP fallback for a reopening
    // whose Year 3 lands before projection Year 1, PROVIDED the exception is
    // stated where the anchor is shown: the section carries the note in plain
    // sight (not only in a popover), so the year below is never read as
    // reopening-anchored.
    const stabilizationBanner = (): RowsSection['banner'] =>
      stab
        ? (stab.anchor_fallback_reason
            ? { testId: 'stabilization-anchor-fallback', text: stabilizationAnchorFallbackNote(stab) ?? '' }
            : undefined)
        : {
            testId: 'stabilization-needs-rerun',
            // The page-level stale-run banner (top of every tab) carries the
            // Re-run button; this line only says the section is one of the
            // figures it names. No second CTA, no pointer to another tab.
            text: 'This deal’s saved run predates the Stabilization section. Re-run the model from the banner at the top of the page to populate it — no other year stands in for it.',
          };

    const stabilizationRows = (): RowDef[] => [
      ...stabYearRows(),
      stabOccRow(),
      stabAdrRow(),
      stabRevRow(),
      stabNoiRow(),
      stabMarginRow(),
    ];

    const exitRows = (): RowDef[] => [
      // FON-44 §3.2 — a hold the deal type set is a labelled default, inline
      // like the Stabilization Year's "(default)", until confirmed/overridden.
      lnk('hold', 'Hold Period',
        has(holdYears) ? `${holdYears} years${holdDealTypeBadge ? ` — ${holdDealTypeBadge}` : ''}` : '—',
        '→ CAPEX (exit)', 'investment',
        { reasonKey: 'hold_years', sub: holdDealTypeBadge ? HOLD_DEAL_TYPE_DEFAULT_EXPLANATION : undefined }),
      cal('exitDate', 'Exit Date', fmtISODate(timeline?.exit_date), { formula: 'Acquisition Date + Hold Period' }),
      // FON-59 R-058 — testers asked for "Exit NOI" in this section. It IS the
      // forward 12-month cash NOI the reversion capitalizes
      // (`returns.terminal_noi_usd` ?? `terminal_noi`, the year hold+1 figure),
      // so it is ONE row carrying both names — never the same number twice.
      lnk('exitNOI', exitNoiLabel(wExitNoiPeriodLabel), money(terminalNoi), '→ Future P&L', 'pl', {
        linkSub: 'projections',
        sub: wExitNoiBasis === 'stabilized'
          ? 'The NOI the exit value capitalizes — the stabilized year\u2019s NOI grown to exit, after the FF&E reserve.'
          : wExitNoiBasis === 'override'
            ? 'The NOI the exit value capitalizes — your Exit NOI override.'
            : wExitNoiBasis === 'sale_year'
              ? 'The NOI the exit value capitalizes — the exit year\u2019s own Cash NOI, not grown, after the FF&E reserve.'
              : 'The NOI the exit value capitalizes — the 12 months after the hold, after the FF&E reserve. Not the stabilized year.',
      }),
      lnk('exitCap', 'Exit Cap Rate', pctv(exitCap), '→ CAPEX (exit)', 'investment', { reasonKey: 'exit_cap_rate' }),
      cal('exitValue', 'Gross Exit Value', money(grossExit), { bold: true, trace: { engine: 'returns', path: 'gross_sale_price' }, formula: 'Exit NOI ÷ Exit Cap Rate', inputs: [{ name: exitNoiLabel(wExitNoiPeriodLabel), from: 'P&L → Future P&L', kind: 'linked' }, { name: 'Exit Cap Rate', from: 'CAPEX assumption', kind: 'input' }] }),
      cal('exitPerKey', 'Exit Value / Key', money(exitPerKey), { formula: 'Gross Exit Value ÷ Keys' }),
      lnk('salesPct', 'Disposition Costs', money(sellingCosts), '→ Returns', 'overview', { linkSub: 'returns-summary', trace: { engine: 'returns', path: 'selling_costs' } }),
      awa('transferPct', 'Transfer Tax'),
    ];

    // ── Development-specific sections ──
    const projectRows = (): RowDef[] => [
      ...identityRows(),
      lnk('pLoc', 'Location', deal?.city ?? '—', '→ Investment Profile', ''),
      ...brandRows(),
      lnk('positioning', 'Positioning', positioningTiers.find((p) => p.id === positioningId)?.label ?? '—', '→ Investment Profile', ''),
      lnk('pKeys', 'Planned Keys', keys != null ? String(keys) : '—', '→ Investment Profile', '', { reasonKey: 'keys' }),
      floorsRow(),
      awa('pSF', 'Planned SF'),
      doc('pZoning', 'Zoning / Entitlement', '—', 'Zoning Report', 'Entitlement Status'),
    ];
    const landRows = (): RowDef[] => [
      doc('landPrice', 'Land Purchase Price', money(landPrice), 'Land Purchase & Sale Agreement', 'Purchase Price'),
      cal('landPerKey', 'Land Cost / Key', perKey(landPrice), { formula: 'Land Purchase Price ÷ Planned Keys' }),
      awa('landClose', 'Land Closing Date'),
      awa('landCostPct', 'Acquisition Costs %'),
      awa('landCosts', 'Acquisition Costs'),
    ];
    const devBudgetRows = (): RowDef[] => [
      cal('bLand', 'Land Cost', money(landPrice), { formula: 'Land Purchase Price + Acquisition Costs' }),
      awa('hardPerKey', 'Hard Cost / Key'),
      cal('hard', 'Hard Costs', money(hardCosts), { trace: { engine: 'capital', path: 'hard_costs' } }),
      awa('softPct', 'Soft Costs %'),
      cal('soft', 'Soft Costs', money(softCosts), { sub: 'Includes pre-opening costs (hiring, training, launch marketing), for now' }),
      awa('ffePerKey', 'FF&E / Key'),
      cal('ffe', 'FF&E', money(ffe)),
      cal('profFees', 'Professional Fees', money(profFees)),
      awa('devFee', 'Development Fee'),
      awa('preOpen', 'Pre-Opening Costs', { reason: 'awaiting_analyst', reasonDetail: 'Not a separate line yet. Put hiring, training and launch marketing in Soft Costs.' }),
      awa('contPct', 'Contingency %'),
      cal('contingency', 'Contingency', money(contingency)),
      lnk('loanFees', 'Financing Costs', money(financingCosts), '→ Financing', 'debt'),
      lnk('interestReserve', 'Interest Reserve', '—', '→ Financing (draw schedule)', 'debt'),
      cal('tdc', 'Total Development Cost', money(totalCapital), { bold: true, trace: { engine: 'capital', path: 'total_capital_usd' }, formula: 'Sum of all development budget lines' }),
      cal('tdcPerKey', 'Development Cost / Key', money(totalPerKey), { formula: 'Total Development Cost ÷ Planned Keys' }),
    ];
    const constFinRows = (): RowDef[] => [
      lnk('loan', 'Construction Loan', money(loan), '→ Financing (construction facility)', 'debt'),
      cal('ltc', 'LTC', pctv(ltc, 1), { formula: 'Construction Loan ÷ Total Development Cost' }),
      lnk('bench', 'Benchmark', '—', '→ Financing (loan terms)', 'debt'),
      doc('spread', 'Spread over Benchmark', '—', 'Construction Loan Term Sheet', 'Pricing'),
      cal('allIn', 'All-In Rate', pctv(wInterestRate), { trace: { engine: 'debt', path: 'interest_rate' }, formula: 'Benchmark + Spread' }),
      lnk('loanFees', 'Financing Costs', money(financingCosts), '→ Financing', 'debt'),
      lnk('draws', 'Loan Draws', '—', '→ Financing (draw schedule)', 'debt'),
      lnk('interestReserve', 'Interest Reserve', '—', '→ Financing (draw schedule)', 'debt'),
      cal('equity', 'Equity Contribution', money(equity), { bold: true, trace: { engine: 'capital', path: 'equity_amount' }, formula: 'Total Development Cost − Construction Loan' }),
      awa('permFin', 'Permanent Financing'),
    ];
    const openingRows = (): RowDef[] => [
      cal('openDate', 'Opening Date', fmtISODate(timeline?.stabilization_date), { formula: 'Land Close + pre-construction + build' }),
      awa('ramp', 'Ramp-Up Period'),
      ...stabYearRows(),
      stabOccRow(),
      stabAdrRow(),
      cal('stabRevPAR', 'Stabilized RevPAR', money(stabRevPar), { formula: 'Stabilized Occupancy × Stabilized ADR' }),
      stabRevRow(),
      stabNoiRow(),
      // Yield on Cost reads the SAME stabilized NOI the row above prints —
      // one year, one numerator (after the FF&E reserve, FON-82). A dash
      // with a reason until the block exists.
      yieldOnCost != null
        ? cal('yieldOnCost', YIELD_ON_COST_LABEL, pctv(yieldOnCost), { formula: YIELD_ON_COST_FORMULA })
        : awa('yieldOnCost', YIELD_ON_COST_LABEL, { reason: 'awaiting_analyst', formula: YIELD_ON_COST_FORMULA }),
    ];

    // FON-59 R-056 — Sources & Uses sits directly under the Property /
    // Project section, before the valuation sections.
    if (cfg === 'dev') {
      return [
        { kind: 'rows', title: 'Project', rows: projectRows() },
        { kind: 'su', title: 'Transaction Sources & Uses' },
        { kind: 'rows', title: 'Land / Site Acquisition', rows: landRows() },
        { kind: 'rows', title: 'Development Budget', action: { label: 'View development details →', tab: 'investment' }, rows: devBudgetRows() },
        { kind: 'rows', title: 'Construction Financing', action: { label: 'View Financing details →', tab: 'debt' }, rows: constFinRows() },
        { kind: 'rows', title: 'Opening & Stabilization', action: { label: `View ${PL_SUB_LABEL.projections} →`, tab: 'pl', sub: 'projections' }, banner: stabilizationBanner(), rows: openingRows() },
        { kind: 'rows', title: 'Exit', rows: exitRows() },
        { kind: 'timeline', title: 'Development Timeline' },
      ];
    }
    if (cfg === 'core') {
      return [
        { kind: 'rows', title: 'Property', note: 'Extracted from diligence documents — override where needed', rows: propertyRows() },
        { kind: 'su', title: 'Transaction Sources & Uses' },
        { kind: 'rows', title: 'Entry', rows: entryRows(), entryDisclosure: true },
        { kind: 'rows', title: 'Capitalization', action: { label: 'View Financing details →', tab: 'debt' }, rows: capitalizationRows() },
        { kind: 'rows', title: 'Exit', rows: exitRows() },
        { kind: 'timeline', title: 'Transaction Timeline' },
      ];
    }
    // value-add
    return [
      { kind: 'rows', title: 'Property', note: 'Extracted from diligence documents — override where needed', rows: propertyRows() },
      { kind: 'su', title: 'Transaction Sources & Uses' },
      { kind: 'rows', title: 'Entry Valuation', rows: entryRows(), entryDisclosure: true },
      { kind: 'rows', title: 'Renovation / CapEx', action: { label: 'View renovation details →', tab: 'investment' }, rows: renovationRows() },
      { kind: 'rows', title: 'Capitalization', action: { label: 'View Financing details →', tab: 'debt' }, rows: capitalizationRows() },
      { kind: 'rows', title: 'Stabilization', action: { label: `View ${PL_SUB_LABEL.projections} →`, tab: 'pl', sub: 'projections' }, banner: stabilizationBanner(), rows: stabilizationRows() },
      { kind: 'rows', title: 'Exit', rows: exitRows() },
      { kind: 'timeline', title: 'Transaction Timeline' },
    ];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cfg, atEntry, isDev, meta, deal, overrides, keys, brand, proposedBrand, positioningId, timeline, outputs, tracedState, holdDealTypeBadge, dealId, liveMode, refreshDeal, priceSource, fullRun]);

  // ─── Review count (real needs-review provenance) ───────────────────────
  const reviewCount = useMemo(() => {
    let n = 0;
    for (const s of sections) if (s.kind === 'rows') for (const r of s.rows) if (r.state === 'needs_review') n++;
    return n;
  }, [sections]);

  const displaySections: SectionSpec[] = useMemo(() => {
    if (!reviewOnly) return sections;
    return sections
      .filter((s): s is RowsSection => s.kind === 'rows')
      .map((s) => ({ ...s, action: undefined, note: undefined, banner: undefined, entryDisclosure: undefined, rows: s.rows.filter((r) => r.state === 'needs_review') }))
      .filter((s) => s.rows.length > 0);
  }, [reviewOnly, sections]);

  // ─── KPI tiles (deal-type-aware) ───────────────────────────────────────
  // QA round 6 (Sam, 2026-12-11) — ONE name for the entry cap: the KPI tile is
  // called what the memo, the PDF and the workbook call it (the worker's
  // `entry_cap_label` chooser, mirrored). It used to say "Going-In Cap".
  const entryCapTileLabel = entryCapLabel(atEntry);
  const kpis: { label: string; value: string; sub?: string }[] = useMemo(() => {
    // One tile, one source: the published stabilized block. Until a run
    // carries one it stays the refusal glyph — the exit-year reversion is a
    // different year on a different basis and is never borrowed for it.
    const stabNoiTile = stabNoi != null
      ? {
          label: STABILIZED_NOI_LABEL,
          value: mm(stabNoi),
          sub: `Stabilization: ${stabYearLabel ?? `Year ${stab?.stabilized_year}`}${stabCalendarYear != null ? ` · ${stabCalendarYear}` : ''}`,
        }
      : { label: STABILIZED_NOI_LABEL, value: REFUSAL_GLYPH, sub: stab ? 'stabilization year not set' : 'published after the next model run' };
    // FON-59 R-052 — the two IRRs sit side by side, each saying which stack
    // it returns to, so a tester who never uploaded debt reads the right one.
    const leveredTile = { label: 'Levered IRR', value: pctv(leveredIrr, 1), sub: 'equity return, after debt' };
    const unleveredTile = { label: 'Unlevered IRR', value: pctv(unleveredIrr, 1), sub: 'asset return, before debt' };
    if (cfg === 'dev') {
      return [
        { label: 'Total Dev. Cost', value: mm(totalCapital) },
        { label: 'Cost / Key', value: money(totalPerKey) },
        stabNoiTile,
        { label: 'Exit Value', value: mm(grossExit), sub: has(exitCap) ? `${fmtPct(exitCap, 2)} exit cap` : undefined },
        leveredTile,
        unleveredTile,
      ];
    }
    if (cfg === 'core') {
      return [
        { label: 'Purchase Price', value: mm(purchase), sub: has(entryCap) ? `${fmtPct(entryCap, 2)} entry cap${atEntry.normalized ? ` ${ON_UNDISPLACED_YEAR_ONE}` : atEntry.entryBasis === 'earlier_run' ? ` · ${ON_EARLIER_RUN}` : ''}` : undefined },
        { label: entryCapTileLabel, value: capNa ?? pctv(entryCap), sub: capNa ? 'see Yield on Cost on Returns' : has(inPlace) ? `${fmtPct(inPlace, 2)} in-place (T-12)` : atEntry.normalized ? ON_UNDISPLACED_YEAR_ONE : atEntry.entryBasis === 'earlier_run' ? ON_EARLIER_RUN : undefined },
        { label: 'Equity', value: mm(equity), sub: has(equity) && has(totalCapital) && totalCapital > 0 ? `${fmtPct(equity / totalCapital, 1)} of total uses` : undefined },
        { label: 'Exit Value', value: mm(grossExit), sub: has(exitCap) ? `${fmtPct(exitCap, 2)} exit cap` : undefined },
        leveredTile,
        unleveredTile,
      ];
    }
    return [
      { label: 'Purchase Price', value: mm(purchase), sub: has(entryCap) ? `${fmtPct(entryCap, 2)} entry cap${atEntry.normalized ? ` ${ON_UNDISPLACED_YEAR_ONE}` : atEntry.entryBasis === 'earlier_run' ? ` · ${ON_EARLIER_RUN}` : ''}${has(inPlace) ? ` · ${fmtPct(inPlace, 2)} in-place (T-12)` : ''}` : undefined },
      { label: 'Total Capitalization', value: mm(totalCapital), sub: has(totalPerKey) ? `${fmtCurrency(totalPerKey)} / key` : undefined },
      { label: 'Renovation', value: mm(renoBudget),
        sub: [
          hasReno && has(keys) ? `${fmtCurrency((renoBudget as number) / keys)} / key` : '',
          hasReno && renoSource?.source ? sourceLabel(renoSource.source) : '',
        ].filter(Boolean).join(' · ') || undefined },
      stabNoiTile,
      leveredTile,
      unleveredTile,
    ];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cfg, atEntry, inPlace, purchase, entryCap, totalCapital, totalPerKey, equity, grossExit, exitCap, terminalNoi, renoBudget, hasReno, keys, leveredIrr, unleveredIrr, stabNoi, stab, stabCalendarYear, stabYearLabel, renoSource?.source]);

  // ─── R-051 — Asking vs Bidding price ───────────────────────────────────
  // One read-only worker call prices the deal at the seller's asking price and
  // at the Target-LIRR bid (existing max-price solver). Refetched when the
  // target or a run changes. Development deals have no purchase price → none.
  const [askBid, setAskBid] = useState<AskingVsBidResponse | null>(null);
  const [askBidError, setAskBidError] = useState<string | null>(null);
  const dealTargetIrr = deal?.target_irr ?? null;
  useEffect(() => {
    if (!liveMode || cfg === 'dev') { setAskBid(null); return; }
    const ac = new AbortController();
    setAskBidError(null);
    api.analysis.pricing.askingVsBid(dealId, ac.signal)
      .then(setAskBid)
      .catch((e: unknown) => {
        if (ac.signal.aborted) return;
        setAskBid(null);
        setAskBidError(workerErrorMessage(e, 'Could not load the asking vs bidding comparison.'));
      });
    return () => ac.abort();
  }, [dealId, liveMode, cfg, dealTargetIrr, runToken, purchase]);

  // A priced scenario mapped onto the SAME tile labels as the base set, so the
  // two sets compare line for line. Price-invariant tiles (Renovation,
  // Stabilized NOI, Exit Value) carry the base value; price-driven tiles read
  // the scenario. Anything the scenario lacks renders "—".
  const scenarioTiles = useCallback(
    (s: PriceScenario): { label: string; value: string; sub?: string }[] =>
      kpis.map((k) => {
        const price = s.purchase_price ?? undefined;
        switch (k.label) {
          case 'Purchase Price':
            return { label: k.label, value: mm(price), sub: has(price) && has(keys) ? `${fmtCurrency(price / keys)} / key` : undefined };
          case 'Total Capitalization':
            return { label: k.label, value: mm(s.total_capitalization ?? undefined), sub: has(s.total_capitalization ?? undefined) && has(keys) ? `${fmtCurrency((s.total_capitalization as number) / keys)} / key` : undefined };
          case 'Equity':
            return { label: k.label, value: mm(s.equity ?? undefined) };
          case entryCapTileLabel: {
            // Entry NOI is price-invariant: entry cap × base price ÷ scenario price.
            if (capNa) return { label: k.label, value: capNa };
            const entryNoi = has(entryCap) && has(purchase) ? entryCap * purchase : undefined;
            return { label: k.label, value: has(entryNoi) && has(price) && price > 0 ? pctv(entryNoi / price) : '—' };
          }
          case 'Levered IRR':
            return { label: k.label, value: pctv(s.levered_irr ?? undefined, 1), sub: k.sub };
          case 'Unlevered IRR':
            return { label: k.label, value: pctv(s.unlevered_irr ?? undefined, 1), sub: k.sub };
          default:
            // Renovation · Stabilized NOI · Exit Value — unchanged by price.
            return k;
        }
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [kpis, keys, entryCap, purchase, entryCapTileLabel],
  );
  const askingKpis = askBid && !askBid.asking_is_model_price ? scenarioTiles(askBid.asking) : kpis;
  const biddingKpis = askBid && askBid.bid_status === 'converged' ? scenarioTiles(askBid.bidding) : null;

  // ─── Return targets + benchmark strip (FON-68) ─────────────────────────
  // The strip compares the CALCULATED levered IRR (canonical returns run)
  // against the analyst's Target Levered IRR on the deal. Display only.
  const targetIrr = deal?.target_irr ?? null;
  const targetMoic = deal?.target_moic ?? null;
  const profileSuggestion = useMemo(
    () => suggestedTarget(returnProfiles.find((p) => p.id === returnProfileId)?.target),
    [returnProfileId],
  );
  const benchmark = useMemo(() => {
    const status = benchmarkStatus(targetIrr, has(leveredIrr) ? leveredIrr : null);
    const statusColor = status === 'Above target' ? 'oklch(45% 0.12 155)' : status === 'Within target' ? prov.green : status === 'Below target' ? 'oklch(50% 0.14 40)' : palette.textMuted;
    const statusBg = status === 'Below target' ? 'oklch(56% 0.12 40 / .12)' : (status === 'Pending' || status === 'No target') ? palette.hairlineSection : 'oklch(45% 0.12 155 / .1)';
    return { target: targetIrr != null ? fmtPct(targetIrr, 1) : '—', actual: pctv(leveredIrr, 1), status, statusColor, statusBg };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetIrr, leveredIrr]);

  // ─── R-050 — stabilized yield on cost: actual vs the analyst's target ───
  // Actual = the same derived figure the Yield on Cost row prints (stabilized
  // year NOI ÷ total capital, both engine outputs). No stabilized year / no
  // capital → actual "—", never a fabricated number.
  const targetYoc = numFromOverride(overrides[TARGET_YOC_KEY]);
  const yocBenchmark = useMemo(() => {
    const actual = has(yieldOnCost) ? yieldOnCost : null;
    const status: 'Pass' | 'Short' | 'Pending' | 'No target set' =
      targetYoc == null ? 'No target set' : actual == null ? 'Pending' : actual >= targetYoc ? 'Pass' : 'Short';
    return { actual, status };
  }, [targetYoc, yieldOnCost]);

  // ─── Popover open / close ──────────────────────────────────────────────
  const openProv = useCallback((e: React.MouseEvent, row: RowDef) => {
    // Nothing to explain yet — unless the row can be overridden (Property
    // Name pre-OM) or is an analyst input, which still open for editing.
    if (row.kind === 'awaiting' && !row.overridePath && !row.dealField) return;
    const b = (e.currentTarget as HTMLElement).getBoundingClientRect();
    const width = 346;
    const vw = typeof window !== 'undefined' ? window.innerWidth : 1440;
    let left = b.left;
    if (left + width > vw - 12) left = Math.max(12, vw - width - 12);
    const caretRight = Math.max(16, Math.min(width - 24, (b.left + b.width / 2) - left));
    const top = b.bottom + 8;
    setEditing(null);
    setPopover({ row, top, left, caretRight });
  }, []);

  const provProps: WhereThisCameFromProps | null = useMemo(() => {
    if (!popover) return null;
    // Editable rows resolve live so the popover reflects a save / restore
    // (value, kind, Original line) without being reopened.
    const editable = !!(popover.row.overridePath || popover.row.dealField);
    const live = editable
      ? sections.flatMap((s) => (s.kind === 'rows' ? s.rows : [])).find((r) => r.id === popover.row.id)
      : undefined;
    const row = live ?? popover.row;
    const t = row.trace ? traceGet(row.trace.engine, row.trace.path) : null;
    const kindLabel = row.overridden ? 'Overridden' : KIND_LABEL[row.kind];
    const kindColor = row.overridden ? popoverKind.overridden : KIND_POPOVER_COLOR[row.kind];
    const where = row.where ?? (row.kind === 'doc' ? (row.docPage ?? row.docName ?? 'Uploaded document')
      : row.kind === 'linked' ? (row.linkLabel ?? 'Another module')
        : row.kind === 'input' ? 'Investment Profile'
          : 'Calculated by Fondok');
    const inputs = (row.inputs ?? []).map((i) => ({
      name: i.name, path: i.from,
      dotColor: i.kind === 'linked' || i.kind === 'doc' ? prov.green : i.kind === 'input' ? prov.blue : prov.gray,
    }));
    const isEditing = editing?.rowId === row.id;
    const startEdit = () => setEditing({ rowId: row.id, draft: row.value === '—' ? '' : row.value });
    const actions: WhereThisCameFromProps['actions'] = [];
    if (row.kind === 'linked' && row.linkTab) {
      actions.push({ label: 'Open module →', primary: true, onClick: () => { navigate(row.linkTab!, row.linkSub); setPopover(null); } });
    }
    if (row.kind === 'doc' && row.docName && !row.overridden) {
      actions.push({ label: 'View source ↗', onClick: () => { navigate(''); setPopover(null); } });
    }
    if (row.dealField === 'name' && !isEditing) {
      actions.push({ label: 'Rename', primary: true, onClick: startEdit });
    }
    if (row.overridePath && !isEditing) {
      actions.push({ label: row.overridden ? 'Edit override' : 'Override', primary: !row.overridden, onClick: startEdit });
      if (row.overridden) {
        actions.push({ label: row.original ? 'Restore sourced value' : 'Clear override', onClick: () => { void restoreOverride(row); } });
      }
    }
    // Override card — "Original: <extracted> · <doc> p.<n>" (+ the stored note).
    const originalLine = row.original
      ? `${row.original.value} · ${row.original.docName?.trim() || 'Offering Memorandum'}${row.original.page != null ? ` p.${row.original.page}` : ''}`
      : '— (awaiting the Offering Memorandum)';
    // FON-74 — the ANALYST's justification, or nothing. The popover has
    // rendered this line since FON-59; what changed is that the string in it
    // is now written by a person.
    const note = row.overridePath ? overrideNoteFor(overrides, row.overridePath) : null;
    const override: WhereThisCameFromProps['override'] = row.overridden && row.overridePath
      ? {
        orig: row.original?.value ?? '—', current: row.value,
        meta: [{ k: 'Original', v: originalLine }, ...(note ? [{ k: 'Note', v: note }] : [])],
      }
      : undefined;
    const editor: WhereThisCameFromProps['editor'] = isEditing && editing
      ? {
        value: editing.draft,
        onChange: (v) => setEditing({ rowId: row.id, draft: v }),
        onSave: () => { if (row.dealField === 'name') void renameProject(editing.draft); else void saveOverride(row, editing.draft); },
        onCancel: () => setEditing(null),
        hint: row.dealField === 'name'
          ? 'Shown in the deal header and the Pipeline. Never changes the Property Name.'
          : 'Overrides keep their original source so you can restore it.',
        saveLabel: row.dealField === 'name' ? 'Save name' : 'Save value',
        placeholder: row.dealField === 'name' ? 'e.g. Project Unicorn' : row.label,
        saving,
        ariaLabel: `${row.label} value`,
      }
      : undefined;
    return {
      kind: kindLabel, kindColor, label: row.label, where, value: row.value,
      valueColor: valueColor(row.kind, !!row.bold, !!row.overridden),
      sub: row.sub,
      source: row.kind === 'doc' && row.docName && !row.overridden ? { doc: row.docName, loc: row.docPage ?? '', text: t?.note ?? '' } : undefined,
      calc: row.kind === 'calc' && (t?.formula || row.formula)
        ? { expr: t?.formula ?? row.formula, numbers: row.formulaNumbers, inputs: inputs.length ? inputs : undefined }
        : undefined,
      override,
      editor,
      actions: actions.length ? actions : undefined,
      position: 'fixed', top: popover.top, left: popover.left, caretRight: popover.caretRight,
      onClose: () => { setEditing(null); setPopover(null); },
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [popover, traceGet, sections, editing, saving, overrides, saveOverride, restoreOverride, renameProject]);

  // FON-59 #4 — `?tab=<tab>&sub=<subtab>` is the sub-tab routing convention;
  // without the `sub` half every "→ Financials (projections)" row landed on
  // Historicals (the target's default).
  function navigate(tab: string, sub?: string) {
    if (!tab) { router.push(`/projects/${dealId}`); return; }
    router.push(`/projects/${dealId}?tab=${tab}${sub ? `&sub=${sub}` : ''}`);
  }

  // Deal-type toggle → confirmation → persist + re-run.
  const onSelectDealType = (id: DealTypeId) => {
    if (id === dealType) return;
    setPendingDealType(id);
    setPopover(null);
  };
  const confirmDealType = () => {
    if (!pendingDealType) return;
    void persist({ deal_type: pendingDealType }, 'Deal type updated — re-running the model…');
    setPendingDealType(null);
  };
  const pendingCfg: Cfg = pendingDealType && isDevelopmentLike(pendingDealType) ? 'dev' : (returnProfileId === 'core' ? 'core' : 'va');

  // ─── Render ────────────────────────────────────────────────────────────
  return (
    <div style={{ fontFamily: fontStack, display: 'flex', flexDirection: 'column', gap: 14, maxWidth: 1320 }}>
      {/* Overview header card */}
      <div style={{ ...cardShell, padding: '12px 16px', display: 'flex', flexDirection: 'column', gap: 3 }}>
        <span style={{ fontSize: 13.5, fontWeight: 700, color: palette.ink }}>Overview</span>
        <span style={{ fontSize: 12.5, color: palette.textSecondary, lineHeight: 1.55, maxWidth: 960 }}>
          The deal on one page — what you&apos;re buying, how it&apos;s capitalized, when each milestone lands,
          and the returns that fall out of it.
        </span>
      </div>

      {/* Review I-5 — the revenue chain is refused for want of a Year-1 basis. */}
      {basisRefusal && (
        <RevenueBasisEntry
          message={basisRefusal.message}
          missing={basisRefusal.missing}
          onSave={saveRevenueBasis}
          running={false}
          editable={liveMode && !!deal}
        />
      )}

      {/* Review bar (only when Fondok flagged values for review) */}
      {reviewCount > 0 && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', fontSize: 11.5, color: palette.textSecondary }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: 7, fontWeight: 600, color: palette.ink }}>
            <ProvenanceDot state="needs_review" size={9} />
            {reviewCount} field{reviewCount === 1 ? '' : 's'} need review
          </span>
          <button
            type="button"
            onClick={() => setReviewOnly((v) => !v)}
            style={{
              fontSize: 11.5, fontWeight: 600, color: palette.ink, fontFamily: 'inherit', cursor: 'pointer',
              background: reviewOnly ? 'oklch(94% 0.05 65)' : '#fff',
              border: `1px solid ${reviewOnly ? 'oklch(80% 0.09 65)' : palette.disabledBorder}`,
              borderRadius: 6, padding: '4px 11px', whiteSpace: 'nowrap',
            }}
          >
            {reviewOnly ? 'Showing review only — clear filter' : 'Filter to these'}
          </button>
          <span style={{ color: palette.textFaint }}>
            Values Fondok flagged as uncertain or contradicted by a second source.
          </span>
        </div>
      )}

      {/* Investment Profile card + return benchmark strip */}
      <div id="overview-investment-profile" style={{ ...cardShell, padding: '11px 16px 12px', display: 'flex', flexDirection: 'column', gap: 11, scrollMarginTop: 16 }}>
        <div style={{ display: 'grid', gridTemplateColumns: '118px 1fr', gap: 16, alignItems: 'center' }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <div style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: '.06em', color: palette.eyebrow, textTransform: 'uppercase', lineHeight: 1.25 }}>
              Investment Profile
            </div>
            <div style={{ fontSize: 10, color: palette.textFaint, lineHeight: 1.35 }}>Deal Type drives the model</div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(168px,1fr))', gap: '9px 18px' }}>
            {/* Deal Type toggle */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0, gridColumn: 'span 2' }}>
              <div style={profileLabel}>Deal Type</div>
              <div style={{ display: 'inline-flex', flexWrap: 'wrap', background: '#f3f2ee', border: `1px solid ${palette.border}`, borderRadius: 6, padding: 2, width: 'fit-content', maxWidth: '100%' }}>
                {DEAL_TYPES.map((d) => {
                  const active = d.id === dealType;
                  return (
                    <button
                      key={d.id}
                      type="button"
                      onClick={() => onSelectDealType(d.id)}
                      style={{
                        fontSize: 11.5, fontFamily: 'inherit', border: 'none', cursor: 'pointer',
                        fontWeight: active ? 700 : 500, color: active ? prov.blue : '#a8a7a2',
                        background: active ? '#fff' : 'transparent', borderRadius: 4, padding: '4px 11px',
                        whiteSpace: 'nowrap', boxShadow: active ? '0 1px 2px rgba(0,0,0,.08)' : 'none',
                      }}
                    >
                      {d.label}
                    </button>
                  );
                })}
              </div>
              <div style={{ fontSize: 10, color: palette.textFaint, lineHeight: 1.3 }}>Configures the underwriting model</div>
            </div>

            {/* R-024 — one "Brand and Positioning" control: choosing the flag
                pre-fills its default positioning (the brand's chain scale);
                the analyst can still change positioning for this property. */}
            <div
              data-testid="brand-and-positioning"
              style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0, gridColumn: 'span 2' }}
            >
              <div style={profileLabel}>Brand and Positioning</div>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(150px,1fr))', gap: 8 }}>
                <ProfileSelect
                  label="Current flag" hint="The existing brand; the proposed brand is on the Property rows" value={brand}
                  options={brandFamilies.flatMap((f) => f.brands.map((b) => ({ value: b.name, label: `${b.name} (${brandPositioningLabel(b)})` })))}
                  onChange={(v) => {
                    // Sam 2026-10-15 — the flag never writes the tier. The worker
                    // records any tier this PATCH carries as the analyst's choice
                    // (`positioning_source = 'analyst'`), which would label a
                    // catalog prefill nobody chose as "Analyst" and block the OM's
                    // brand → STR-scale suggestion for good. The brand's scale is
                    // shown as a suggestion below while the deal has no tier; the
                    // Positioning select beside this one changes the tier explicitly.
                    void persist({ brand: v });
                  }}
                />
                <ProfileSelect
                  label="Positioning" hint="Chosen per property · a brand's STR scale is only a suggestion" value={positioningDraft?.value ?? positioningId}
                  options={positioningTiers.map((p) => ({ value: p.id, label: p.label }))}
                  onChange={(v) => {
                    if (v === positioningId) { setPositioningDraft(null); return; }
                    if (v === 'default') { setPositioningDraft(null); void persist({ positioning: v }); return; }
                    setPositioningDraft((d) => ({ value: v, note: d?.note ?? '' }));
                  }}
                />
              </div>
              {positioningDraft && (
                <InlineEditControls
                  onSave={() => void savePositioning()}
                  onCancel={() => setPositioningDraft(null)}
                  note={positioningDraft.note}
                  onNote={(note) => setPositioningDraft((d) => (d ? { ...d, note, noteMissing: false } : d))}
                  noteError={positioningDraft.noteMissing ? NOTE_REQUIRED_MESSAGE : null}
                  noteTestId="positioning-note"
                  noteLabel="Positioning — override justification"
                  saveTestId="positioning-save"
                />
              )}
              {/* The current flag's STR chain scale, offered while the deal has no
                  tier. Nothing is written until the analyst selects it. */}
              {(() => {
                if (positioningId !== 'default' || positioningDraft) return null;
                const suggested = brandDefaultPositioning(brand);
                const label = suggested ? positioningTiers.find((p) => p.id === suggested)?.label : null;
                if (!suggested || !label) return null;
                return (
                  <div
                    data-testid="positioning-suggestion"
                    style={{ fontSize: 10.5, color: palette.textFaint, lineHeight: 1.35, overflowWrap: 'anywhere' }}
                  >
                    No tier chosen — {brand} suggests STR {label}.{' '}
                    <button
                      type="button"
                      data-testid="positioning-suggestion-apply"
                      onClick={() => setPositioningDraft({ value: suggested, note: `${brand} is published in the STR ${label} chain scale.` })}
                      style={{ background: 'none', border: 'none', padding: 0, font: 'inherit', fontWeight: 600, color: prov.blue, cursor: 'pointer', textDecoration: 'underline' }}
                    >
                      Use {label}
                    </button>
                    {' '}(recorded as your choice), or wait for the Offering Memorandum&apos;s brand to suggest one.
                  </div>
                );
              })()}
              {/* Sam 2026-10-15 — where the tier came from stays visible: the
                  OM's brand → STR chain scale (document + page), or Analyst.
                  Changing the select above is the override (worker records it
                  as the analyst's). */}
              {(() => {
                const chip = positioningSourceChip(deal);
                if (!chip) return null;
                const color = chip.kind === 'om_brand_str_scale' ? prov.green : chip.kind === 'analyst' ? prov.blue : palette.textFaint;
                return (
                  <div
                    data-testid="positioning-source"
                    data-source={chip.kind}
                    title={chip.title}
                    style={{
                      alignSelf: 'flex-start', maxWidth: '100%', fontSize: 10.5, fontWeight: 600, color,
                      border: `1px solid ${palette.disabledBorder}`, borderRadius: 999, padding: '2px 8px',
                      overflowWrap: 'anywhere', lineHeight: 1.35,
                    }}
                  >
                    {chip.text}
                  </div>
                );
              })()}
            </div>
            {/* Sam #6 / FON-96 — Market / Submarket (deals.market / deals.submarket,
                and the taxonomy keys when picked from the loaded CoStar list).
                Shown and correctable after creation; feeds no engine (no re-run). */}
            <MarketSubmarketField
              market={deal?.market}
              submarket={deal?.submarket}
              strMarketId={deal?.str_market_id}
              submarketId={deal?.submarket_id}
              marketSource={deal?.market_source}
              onSave={persistMarket}
            />
            {/* FON-98 — the reopening / opening date (deals.reopening_date).
                Rani + Eshan: the stabilization default is Year 3 of operations;
                for a material repositioning / re-flag it counts from the
                reopening date, else from the acquisition close. A deal column;
                since topline v2 it also ends the penetration ramp, so a CHANGED
                date carries the analyst's note (`reopening_date_note`, review
                I-6). Saving re-runs the model so the stabilization block and
                the ramp re-anchor. A clear needs no note. */}
            <ReopeningDateField
              value={deal?.reopening_date ?? null}
              anchorLabel={stabilizationAnchorLabel(stab)}
              fallbackNote={stabilizationAnchorFallbackNote(stab)}
              onSave={(v, note) => persist(
                { reopening_date: v, reopening_date_note: note ?? '' },
                v ? 'Reopening date saved — re-running the model (stabilization re-anchors)…' : 'Reopening date cleared — re-running the model (Year 3 after close)…',
              )}
            />
            {/* FON-68 / R-049 — ONE target control: the return-profile preset
                fills Target LIRR (explicit action) and the analyst edits the
                number. Source of truth for the benchmark strip + Returns →
                Pricing. Unset renders "—"; nothing defaults. */}
            <TargetField
              label={TARGET_LIRR_LABEL}
              hint="Preset fills the band; edit the number · benchmark and pricing hurdle"
              preset={{
                value: returnProfileId,
                options: returnProfiles.map((p) => ({ value: p.id, label: `${p.label} (${p.target})` })),
                onChange: (v) => void persistPreset(v),
              }}
              value={targetIrr}
              unit="%"
              step={0.5}
              onSave={(v) => void persistTarget({ target_irr: v })}
              action={targetIrr == null && profileSuggestion ? {
                label: `Use profile ${profileSuggestion.kind} (${profileSuggestion.pct}%)`,
                onClick: () => void persistTarget({ target_irr: profileSuggestion.pct / 100 }),
              } : undefined}
            />
            <TargetField
              label="Target MOIC"
              hint="Analyst input · pricing hurdle"
              value={targetMoic}
              unit="x"
              step={0.05}
              onSave={(v) => void persistTarget({ target_moic: v })}
            />
            <TargetField
              label={TARGET_YOC_LABEL}
              hint="Analyst input · stabilized year · benchmark only"
              value={targetYoc}
              unit="%"
              step={0.25}
              onSave={(v) => void persistYocTarget(v)}
            />
          </div>
        </div>

        {/* Return benchmark strip */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap', background: palette.surfaceTint, border: `1px solid ${palette.border}`, borderRadius: 7, padding: '8px 12px' }}>
          <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.06em', color: palette.eyebrow, textTransform: 'uppercase' }}>Return benchmark</span>
          <span style={{ fontSize: 11.5, color: palette.textSecondary }}>Target levered IRR <b style={{ color: prov.blue }}>{benchmark.target}</b></span>
          <span style={{ fontSize: 11.5, color: palette.textSecondary }}>Calculated <b style={{ color: prov.green }}>{benchmark.actual}</b></span>
          <span style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: '.03em', textTransform: 'uppercase', color: benchmark.statusColor, background: benchmark.statusBg, borderRadius: 5, padding: '3px 8px' }}>{benchmark.status}</span>
          {targetIrr == null && (
            <span style={{ fontSize: 10.5, color: palette.textMuted }}>Set Target LIRR above</span>
          )}
          <span style={{ fontSize: 10.5, color: palette.textFaint, marginLeft: 'auto' }}>Benchmark only — it does not drive the model</span>
        </div>

        {/* R-050 — stabilized yield on cost vs target (Pass / Short). */}
        <div data-testid="yoc-benchmark" style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap', background: palette.surfaceTint, border: `1px solid ${palette.border}`, borderRadius: 7, padding: '8px 12px' }}>
          <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '.06em', color: palette.eyebrow, textTransform: 'uppercase' }}>Yield on cost benchmark (on NOI after FF&E reserve)</span>
          <span style={{ fontSize: 11.5, color: palette.textSecondary }}>Target stabilized YoC <b data-testid="yoc-target" style={{ color: prov.blue }}>{targetYoc != null ? fmtPct(targetYoc, 2) : '—'}</b></span>
          <span style={{ fontSize: 11.5, color: palette.textSecondary }}>Actual{stab ? ` (${stabYearLabel})` : ''}: <b data-testid="yoc-actual" style={{ color: prov.green }}>{yocBenchmark.actual != null ? fmtPct(yocBenchmark.actual, 2) : '—'}</b></span>
          <span data-testid="yoc-status" style={{
            fontSize: 10.5, fontWeight: 700, letterSpacing: '.03em', textTransform: 'uppercase', borderRadius: 5, padding: '3px 8px',
            color: yocBenchmark.status === 'Pass' ? 'oklch(45% 0.12 155)' : yocBenchmark.status === 'Short' ? 'oklch(50% 0.14 40)' : palette.textMuted,
            background: yocBenchmark.status === 'Pass' ? 'oklch(45% 0.12 155 / .1)' : yocBenchmark.status === 'Short' ? 'oklch(56% 0.12 40 / .12)' : palette.hairlineSection,
          }}>{yocBenchmark.status}</span>
          {yocBenchmark.actual == null && (
            <span style={{ fontSize: 10.5, color: palette.textMuted }}>{stab ? 'Actual needs total capital from the model run' : 'Published after the next model run'}</span>
          )}
        </div>
      </div>

      {/* KPI tiles — R-053: one baseline for every primary number in the row.
          R-051: acquisition deals show two comparable sets side by side —
          Asking (seller's ask) and Bidding (solved from Target LIRR). */}
      {cfg === 'dev' ? (
        <div data-testid="overview-kpis" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(150px,1fr))', gap: 12 }}>
          {kpis.map((k) => (
            <KpiTile key={k.label} label={k.label} value={k.value} sub={k.sub} alignValues data-testid={`overview-kpi-${slug(k.label)}`} />
          ))}
        </div>
      ) : (
        <div data-testid="overview-price-sets" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(min(100%,460px),1fr))', gap: 14 }}>
          <div data-testid="overview-asking-set" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <PriceSetHeader
              title="Asking price"
              detail={askBid?.asking_message
                ? `${askBid.asking_price_label} · ${askBid.asking_message}`
                : askBid
                ? `${askBid.asking_price_label}${askBid.asking_is_model_price ? ' · the modeled Base Case' : ` · re-priced from the modeled ${fmtMillions(askBid.model_purchase_price, 2)}, with the loan and equity re-sized`}`
                : 'The modeled Base Case purchase price'}
            />
            <div data-testid="overview-kpis" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(130px,1fr))', gap: 12 }}>
              {askingKpis.map((k) => (
                <KpiTile key={k.label} label={k.label} value={k.value} sub={k.sub} alignValues data-testid={`overview-kpi-${slug(k.label)}`} />
              ))}
            </div>
          </div>
          <div data-testid="overview-bidding-set" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <PriceSetHeader
              title="Bidding price"
              detail={targetIrr != null && askBid?.bid_status === 'not_available'
                ? `Target LIRR ${fmtPct(targetIrr, 1)} · no bid solved`
                : targetIrr != null
                ? `Solved backward to the ${fmtPct(targetIrr, 1)} Target LIRR · loan and equity re-sized at the bid, all other assumptions held`
                : 'Solved backward from Target LIRR'}
            />
            {biddingKpis ? (
              <div data-testid="overview-kpis-bid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(130px,1fr))', gap: 12 }}>
                {biddingKpis.map((k) => (
                  <KpiTile key={k.label} label={k.label} value={k.value} sub={k.sub} alignValues data-testid={`overview-bid-kpi-${slug(k.label)}`} />
                ))}
              </div>
            ) : (
              <div
                data-testid="overview-bid-pending"
                style={{ ...cardShell, flex: 1, minHeight: 96, display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 10, padding: '14px 16px', fontSize: 12.5, color: palette.textMuted, textAlign: 'center' }}
              >
                {targetIrr == null || askBid?.bid_status === 'no_target'
                  ? <span><b style={{ color: palette.ink }}>Set Target LIRR to solve</b> — the Investment Profile above sets the hurdle the bid is solved to.</span>
                  : askBid?.bid_message
                    ? <span>{askBid.bid_message}</span>
                    : askBidError
                      ? <span>Bid price unavailable: {askBidError}</span>
                      : liveMode
                        ? <span>Solving the bid price…</span>
                        : <span>The bid price is solved by the live model — open a worker-backed deal.</span>}
              </div>
            )}
          </div>
        </div>
      )}

      {/* FON-41 R-060 — the Future P&L at a glance: Total Revenue and NOI
          (before FF&E reserve) per projected year, straight from the revenue
          and expense engines, with the deep link to P&L → Future P&L. */}
      <FuturePLSummaryCard outputs={outputs} onOpen={() => navigate('pl', 'projections')} />

      {/* Deal-type-aware sections */}
      {displaySections.map((s, i) => {
        if (s.kind === 'su') return <SourcesUsesSection key={`su-${i}`} title={s.title} outputs={outputs} keys={keys} money={money} onRowClick={openProv} tracedState={tracedState} />;
        if (s.kind === 'timeline') return <TimelineSectionCard key={`tl-${i}`} title={s.title} timeline={timeline} liveMode={liveMode} holdYears={holdYears} />;
        const headerNote: ReactNode = s.action
          ? (
            <span onClick={() => navigate(s.action!.tab, s.action!.sub)} style={{ color: palette.linkBlue, cursor: 'pointer', fontWeight: 600, whiteSpace: 'nowrap' }}>
              {s.action.label}
            </span>
          )
          : s.note;
        return (
          <SectionCard
            key={s.title}
            title={s.title}
            note={headerNote}
            // Slug of the section title — a stable hook so a test can scope to
            // one section instead of guessing at a text match that also hits
            // the KPI tiles ("Stabilized NOI" is both a tile and a row).
            data-testid={`overview-section-${slug(s.title)}`}
          >
            {s.banner && (
              <div
                role="status"
                data-testid={s.banner.testId}
                style={{
                  display: 'flex', alignItems: 'flex-start', gap: 8,
                  background: 'oklch(96% 0.04 85)', border: '1px solid oklch(85% 0.08 80)',
                  borderRadius: 7, padding: '9px 12px', marginBottom: 14,
                  fontSize: 12, lineHeight: 1.5, color: palette.hoverInk,
                }}
              >
                <AlertTriangle size={13} aria-hidden="true" style={{ flexShrink: 0, marginTop: 2 }} />
                <span>{s.banner.text}</span>
              </div>
            )}
            {(() => {
              // Optional rows no document or input has filled — a bare "—" with
              // nothing to explain it — fold away behind one line, so the first
              // tab a reader opens is not a column of unexplained dashes. Rows
              // that carry a reason, an editor or a refusal key stay: they say
              // why they are empty, or can be filled here.
              const optionalEmpty = (r: RowDef) =>
                r.kind === 'awaiting' && r.value === REFUSAL_GLYPH && !r.overridePath && !r.dealField && r.reason == null && !r.reasonKey;
              // A section with its own banner (Stabilization) already explains
              // its dashes — nothing folds there.
              const expanded = !!expandedSections[s.title] || !!s.banner;
              const hidden = expanded ? [] : s.rows.filter(optionalEmpty);
              const shown = expanded ? s.rows : s.rows.filter((r) => !optionalEmpty(r));
              return (
                <>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(300px,1fr))', gap: '0 32px' }}>
                    {shown.map((r) => <OverviewRow key={r.id} row={r} onClick={openProv} />)}
                  </div>
                  {!s.banner && (hidden.length > 0 || (expanded && s.rows.some(optionalEmpty))) && (
                    <button
                      type="button"
                      data-testid={`overview-section-${slug(s.title)}-toggle-empty`}
                      onClick={() => setExpandedSections((m) => ({ ...m, [s.title]: !expanded }))}
                      style={{ marginTop: 8, fontSize: 11.5, color: palette.linkBlue, background: 'none', border: 'none', padding: 0, cursor: 'pointer', fontFamily: 'inherit', fontWeight: 600 }}
                    >
                      {expanded
                        ? 'Hide fields not in documents'
                        : `Show ${hidden.length} field${hidden.length === 1 ? '' : 's'} not in documents`}
                    </button>
                  )}
                </>
              );
            })()}
            {s.entryDisclosure && <EntryNoiDisclosure outputs={outputs} style={{ marginTop: 10 }} />}
          </SectionCard>
        );
      })}

      {/* R-061 — the former Returns tab, in full: Returns Summary · Sensitivities
          (Live Assumptions sandbox + grids) · Pricing (Max Price Solver + grid). */}
      <ReturnsSection />

      {/* Where this came from — anchored provenance popover */}
      {provProps && (
        <>
          <div onClick={() => { setEditing(null); setPopover(null); }} style={{ position: 'fixed', inset: 0, zIndex: 30 }} aria-hidden />
          <WhereThisCameFrom {...provProps} style={{ zIndex: 31 }} />
        </>
      )}

      {/* Deal-type change confirmation — "Update model" re-runs */}
      {pendingDealType && (
        <>
          <div onClick={() => setPendingDealType(null)} style={{ position: 'fixed', inset: 0, background: 'rgba(16,24,40,.34)', zIndex: 80 }} aria-hidden />
          <div role="dialog" aria-label="Change deal type" style={{ position: 'fixed', left: '50%', top: '22vh', transform: 'translateX(-50%)', width: 432, background: '#fff', borderRadius: 11, boxShadow: '0 24px 56px rgba(16,24,40,.28)', zIndex: 81, padding: '22px 24px', display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ fontSize: 15, fontWeight: 700, color: palette.ink }}>
              Change deal type to {dealTypeLabel(pendingDealType)}?
            </div>
            <div style={{ fontSize: 12.5, color: palette.hoverInk, lineHeight: 1.55 }}>
              Changing the deal type will update the assumptions and modeling sections used for this investment.
              Existing values that are no longer applicable will be preserved but removed from the active model.
            </div>
            <div style={{ background: palette.surfaceTint, border: `1px solid ${palette.border}`, borderRadius: 8, padding: '10px 12px', display: 'flex', flexDirection: 'column', gap: 5 }}>
              <div style={{ fontSize: 10, fontWeight: 700, letterSpacing: '.05em', color: palette.eyebrow, textTransform: 'uppercase' }}>Sections after the change</div>
              <div style={{ fontSize: 12, color: palette.ink, lineHeight: 1.5 }}>{sectionTitles(pendingCfg)}</div>
            </div>
            <div style={{ display: 'flex', gap: 10, justifyContent: 'flex-end', marginTop: 2 }}>
              <button type="button" onClick={() => setPendingDealType(null)} style={secondaryBtn}>Cancel</button>
              <button type="button" onClick={confirmDealType} style={primaryBtn}>Update model</button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────
// Section row — canonical Overview row (dot · label · link · value), clickable
// to open the "Where this came from" popover.
// ─────────────────────────────────────────────────────────────────────────
function OverviewRow({ row, onClick }: { row: RowDef; onClick: (e: React.MouseEvent, row: RowDef) => void }) {
  const color = valueColor(row.kind, !!row.bold, !!row.overridden);
  const showDot = row.kind === 'doc' || row.kind === 'linked' || row.state === 'needs_review';
  const underline = row.kind === 'input' || row.overridden ? 'underline dotted' : 'none';
  // Phase 4.4 — a bare dash on a row whose assumption key the worker has
  // refused gets the reason on hover. Null reason (every build today, and
  // every row with no `reasonKey`) renders the glyph and nothing else.
  const resolved = useRefusal(row.reasonKey);
  const reason = resolved ?? row.reason ?? null;
  const refusable = row.value === REFUSAL_GLYPH && reason != null;
  // Awaiting rows are inert — unless they can be overridden / edited (FON-59).
  const interactive = row.kind !== 'awaiting' || !!row.overridePath || !!row.dealField;
  return (
    <div
      onClick={(e) => onClick(e, row)}
      style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, fontSize: 13,
        padding: '7px 0', cursor: interactive ? 'pointer' : 'default', borderBottom: `1px solid ${palette.hairlineRow}`,
      }}
    >
      {/* The label span stays a direct child of this wrapper (tests walk
          label → wrapper → row); a `labelSub` stacks beneath it. */}
      <span style={row.labelSub
        ? { display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 1, minWidth: 0 }
        : { display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}
      >
        <span style={{ color: palette.textSecondary, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{row.label}</span>
        {row.labelSub && (
          <span data-testid="overview-row-label-sub" style={{ fontSize: 11, color: palette.textMuted, lineHeight: 1.3, whiteSpace: 'normal' }}>
            {row.labelSub}
          </span>
        )}
      </span>
      <span style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
        {showDot && <ProvenanceDot state={row.state} size={8} review={row.state === 'needs_review'} />}
        <span style={{ color, fontWeight: row.bold ? 700 : 400, textDecoration: underline, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>
          {row.valueNode ?? (refusable ? <Refused reason={reason} detail={row.reasonDetail} /> : row.value)}
        </span>
      </span>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────
// Investment Profile select (Brand / Positioning). The return profile is now
// the preset on the Target LIRR control (R-049).
// ─────────────────────────────────────────────────────────────────────────
function ProfileSelect({
  label, hint, value, options, onChange,
}: {
  label: string; hint: string; value: string;
  options: { value: string; label: string }[];
  onChange: (v: string) => void;
}) {
  const known = options.some((o) => o.value === value);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0 }}>
      <div style={profileLabel}>{label}</div>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        style={{
          width: '100%', fontSize: 11.5, fontFamily: 'inherit', fontWeight: 600, color: prov.blue,
          background: palette.surfaceTint, border: `1px solid ${palette.disabledBorder}`, borderRadius: 6,
          padding: '5px 9px', cursor: 'pointer', textOverflow: 'ellipsis',
        }}
      >
        {!known && value && <option value={value}>{value}</option>}
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
      <div style={{ fontSize: 10, color: palette.textFaint, lineHeight: 1.3 }}>{hint}</div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────
// FON-98 — Reopening / opening date (deals.reopening_date). An analyst input
// (blue assumption dot). Blank = no reopening → the stabilization default
// counts Year 3 from the acquisition close; a date → Year 3 from the first
// full operating year after it. Tab / blur / Enter on a CHANGED date, or the ×,
// opens the justification row (review I-6 — the date ends the topline ramp);
// Save sends the change with its note.
// ─────────────────────────────────────────────────────────────────────────
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
// A year still being typed reads as 0002: it is not a date yet.
const isFullDate = (v: string) => ISO_DATE.test(v) && Number(v.slice(0, 4)) >= 1900;
function ReopeningDateField({
  value, anchorLabel, fallbackNote, onSave,
}: {
  value: string | null;
  /** The anchor the latest run resolved ("Year 3 after reopening (Mar 2027)"). */
  anchorLabel: string | null;
  /** Why a saved reopening date could not anchor the default, when it could not. */
  fallbackNote: string | null;
  /** Resolves `false` when the save was refused, so the field can retry it.
   *  `note` is the analyst's justification (always given for a date). */
  onSave: (v: string | null, note?: string) => void | Promise<boolean | void>;
}) {
  const shown = value && ISO_DATE.test(value) ? value : '';
  const [draft, setDraft] = useState(shown);
  // Review I-6 — a changed or cleared date waits here until the analyst says why.
  const [askingWhy, setAskingWhy] = useState(false);
  const [note, setNote] = useState('');
  const [noteMissing, setNoteMissing] = useState(false);
  // One edit = one save. Enter blurs the input (the TargetField pattern) so
  // the single resulting blur commits; ``pending`` remembers what was sent
  // until the saved value comes back through ``value``, so a blur that lands
  // while the PATCH is in flight cannot send the same edit twice.
  const pending = useRef<string | null>(null);
  useEffect(() => { setDraft(shown); pending.current = null; setAskingWhy(false); setNote(''); }, [shown]);
  const send = (next: string | null, why?: string) => {
    if (pending.current === (next ?? '')) return;
    pending.current = next ?? '';
    // A REFUSED save (worker 4xx/5xx, demo deal) never changes `value`, so the
    // effect above never clears the guard — the analyst's next blur with the
    // same date was silently dropped and only a different date could be sent.
    // Release the guard on a refusal; a landed save clears it through `value`.
    void Promise.resolve(onSave(next, why)).then((ok) => {
      if (ok === false && pending.current === (next ?? '')) pending.current = null;
    });
  };
  const commit = () => {
    const t = draft.trim();
    const next: string | null = t === '' ? null : t;
    if (next != null && !isFullDate(next)) { setDraft(shown); return; }
    setAskingWhy(next !== (shown || null));
  };
  const clearDate = () => { setDraft(''); setAskingWhy(true); };
  const saveWithNote = () => {
    const t = draft.trim();
    if (t !== '' && !isFullDate(t)) return;
    if (t === shown) { cancelPending(); return; }
    const why = note.trim();
    if (!why) { setNoteMissing(true); return; }
    send(t === '' ? null : t, why);
  };
  const cancelPending = () => { setAskingWhy(false); setNote(''); setNoteMissing(false); setDraft(shown); };
  const hint = fallbackNote
    ?? (shown
      ? `Stabilization default: ${anchorLabel ?? 'Year 3 after reopening'} · saving re-runs the model`
      : 'Optional · only if the hotel closes or is new, leave blank if it stays open: the hotel earns nothing before this date (pre-opening costs go in Soft Costs), and the ramp and stabilization default count from it; blank = Year 3 after close');
  return (
    <div data-testid="reopening-date-field" style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0 }}>
      <div style={{ ...profileLabel, display: 'flex', alignItems: 'center', gap: 5 }}>
        <ProvenanceDot state="assumption" size={7} title="Analyst input" />
        Reopening / opening date
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
        <input
          type="date"
          aria-label="Reopening / opening date"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            // Enter leaves the field; the blur that follows is the ONE commit.
            if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); }
            // Chrome's Tab stops on the calendar icon INSIDE the input, so no blur fires.
            if (e.key === 'Tab' && !e.shiftKey && isFullDate(draft)) commit();
            if (e.key === 'Escape') cancelPending();
          }}
          style={{
            flex: 1, minWidth: 0, fontSize: 11.5, fontFamily: 'inherit', fontWeight: 600, color: prov.blue,
            background: palette.surfaceTint, border: `1px solid ${palette.disabledBorder}`, borderRadius: 6,
            padding: '4px 8px',
          }}
        />
        {shown && (
          <button
            type="button"
            aria-label="Clear reopening / opening date"
            title="Clear — the default returns to Year 3 after acquisition close"
            onClick={clearDate}
            style={{ border: 'none', background: 'none', cursor: 'pointer', color: palette.textMuted, fontSize: 13, lineHeight: 1, padding: '0 2px', fontFamily: 'inherit' }}
          >
            ×
          </button>
        )}
      </div>
      {askingWhy && (
        <InlineEditControls
          onSave={saveWithNote}
          onCancel={cancelPending}
          note={note}
          onNote={(v) => { setNote(v); setNoteMissing(false); }}
          noteError={noteMissing ? NOTE_REQUIRED_MESSAGE : null}
          noteTestId="reopening-date-note"
          noteLabel="Reopening date — override justification"
          saveTestId="reopening-date-save"
        />
      )}
      <div style={{ fontSize: 10, color: palette.textFaint, lineHeight: 1.3 }}>{hint}</div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────
// FON-68 — Investment Profile return target (Target Levered IRR / Target MOIC).
// An analyst input (blue assumption dot). Unset renders "—" in the input
// with the optional explicit action beside it; Enter / blur saves; the ×
// clears (writes null). Percent targets are typed as "15" and stored 0.15.
// ─────────────────────────────────────────────────────────────────────────
function TargetField({
  label, hint, value, unit, step, onSave, action, preset,
}: {
  label: string; hint: string; value: number | null; unit: '%' | 'x'; step: number;
  onSave: (v: number | null) => void;
  action?: { label: string; onClick: () => void };
  /** R-049 — a preset select that FILLS the target (the return profile). */
  preset?: { value: string; options: { value: string; label: string }[]; onChange: (v: string) => void };
}) {
  const shown = value == null ? '' : unit === '%' ? String(Math.round(value * 1000) / 10) : String(Math.round(value * 100) / 100);
  const [draft, setDraft] = useState(shown);
  useEffect(() => { setDraft(shown); }, [shown]);
  const commit = () => {
    const t = draft.trim();
    if (t === '') { if (value != null) onSave(null); return; }
    const n = Number(t);
    if (!Number.isFinite(n)) { setDraft(shown); return; }
    const next = unit === '%' ? n / 100 : n;
    // FON-63 — the shared no-op comparison (a percent target is stored as a
    // fraction, a MOIC target as the multiple itself). Unchanged → no write.
    if (isNoOpEdit(next, value, unit === '%' ? 'pct_fraction' : 'ratio')) return;
    onSave(next);
  };
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0 }}>
      <div style={{ ...profileLabel, display: 'flex', alignItems: 'center', gap: 5 }}>
        <ProvenanceDot state="assumption" size={7} title="Analyst input" />
        {label}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
        {preset && (
          <select
            aria-label={`${label} preset`}
            title="Return profile preset — fills the target band"
            value={preset.value}
            onChange={(e) => preset.onChange(e.target.value)}
            style={{
              flex: '0 1 auto', minWidth: 0, maxWidth: '58%', fontSize: 11.5, fontFamily: 'inherit', fontWeight: 600, color: prov.blue,
              background: palette.surfaceTint, border: `1px solid ${palette.disabledBorder}`, borderRadius: 6,
              padding: '5px 6px', cursor: 'pointer', textOverflow: 'ellipsis',
            }}
          >
            {!preset.options.some((o) => o.value === preset.value) && preset.value && <option value={preset.value}>{preset.value}</option>}
            {preset.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        )}
        <div style={{ position: 'relative', flex: 1, minWidth: 56 }}>
          <input
            type="number"
            step={step}
            aria-label={`${label} value`}
            placeholder="—"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); (e.currentTarget as HTMLInputElement).blur(); } }}
            style={{
              width: '100%', fontSize: 11.5, fontFamily: 'inherit', fontWeight: 600, color: prov.blue,
              background: palette.surfaceTint, border: `1px solid ${palette.disabledBorder}`, borderRadius: 6,
              padding: '5px 22px 5px 9px', fontVariantNumeric: 'tabular-nums',
            }}
          />
          <span style={{ position: 'absolute', right: 8, top: '50%', transform: 'translateY(-50%)', fontSize: 11, color: palette.textMuted, pointerEvents: 'none' }}>{unit}</span>
        </div>
        {value != null && (
          <button type="button" aria-label={`Clear ${label}`} title="Clear target" onClick={() => onSave(null)}
            style={{ background: 'none', border: 'none', color: palette.textMuted, cursor: 'pointer', fontSize: 13, padding: '0 2px', fontFamily: 'inherit' }}>
            ×
          </button>
        )}
      </div>
      {action && (
        <button type="button" onClick={action.onClick}
          style={{ alignSelf: 'flex-start', background: 'none', border: 'none', padding: 0, fontFamily: 'inherit', fontSize: 10.5, fontWeight: 600, color: palette.linkBlue, cursor: 'pointer' }}>
          {action.label}
        </button>
      )}
      <div style={{ fontSize: 10, color: palette.textFaint, lineHeight: 1.3 }}>{hint}</div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────
// Sources & Uses — single section, Sources (left) / Uses (right) columns
// (Amount / Key / %) + "Equity is the calculated plug" note. From the capital
// engine arrays. FON-59 R-056 fixed the column order and moved the section
// directly under Property.
// ─────────────────────────────────────────────────────────────────────────
interface CapitalLine { label: string; amount: number; pct?: number | null; is_total?: boolean }

function SourcesUsesSection({
  title, outputs, keys, money, onRowClick, tracedState,
}: {
  title: string;
  outputs: EngineOutputsResponse | null;
  keys: number | undefined;
  money: (v: number | undefined) => string;
  onRowClick: (e: React.MouseEvent, row: RowDef) => void;
  tracedState: (engine: 'capital' | 'returns' | 'debt' | 'expense', path: string) => ValueState | null;
}) {
  const uses = getEngineField<CapitalLine[]>(outputs, 'capital', 'uses') ?? [];
  const sources = getEngineField<CapitalLine[]>(outputs, 'capital', 'sources') ?? [];
  const usesTotal = uses.find((r) => r.is_total)?.amount ?? uses.reduce((s, r) => (r.is_total ? s : s + (r.amount ?? 0)), 0);
  const sourcesTotal = sources.find((r) => r.is_total)?.amount ?? sources.reduce((s, r) => (r.is_total ? s : s + (r.amount ?? 0)), 0);

  const suGrid = 'minmax(88px,1fr) minmax(76px,96px) minmax(58px,82px) minmax(40px,50px)';

  const classify = (label: string): ValueKind => {
    if (/senior loan|senior debt|loan|key money/i.test(label)) return 'linked';
    if (/equity/i.test(label)) return 'calc';
    if (/purchase/i.test(label)) return 'calc';
    return 'calc';
  };
  const toRow = (l: CapitalLine, side: 'uses' | 'sources'): RowDef => {
    const total = !!l.is_total;
    const kind: ValueKind = total ? 'calc' : classify(l.label);
    return {
      id: `${side}-${l.label}`, label: l.label, kind, value: money(l.amount), bold: total,
      state: total ? 'calculated' : (tracedState('capital', `${side}.${l.label}`) ?? kindToState(kind)),
      linkLabel: kind === 'linked' ? (/key money/i.test(l.label) ? '→ Partnership' : '→ Financing') : undefined,
      linkTab: kind === 'linked' ? (/key money/i.test(l.label) ? 'partnership' : 'debt') : undefined,
    };
  };

  const columns: { heading: string; rows: CapitalLine[]; total: number; footnote?: ReactNode }[] = [
    { heading: 'Sources', rows: sources, total: sourcesTotal, footnote: 'Equity is the calculated plug — total uses less all other sources.' },
    { heading: 'Uses', rows: uses, total: usesTotal },
  ];

  return (
    <SectionCard title={title} data-testid={`overview-section-${slug(title)}`}>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(340px,1fr))', gap: '14px 36px' }}>
        {columns.map((col) => (
          <div key={col.heading}>
            <div style={{ display: 'grid', gridTemplateColumns: suGrid, fontSize: 10.5, fontWeight: 700, letterSpacing: '.05em', color: palette.textFaint, textTransform: 'uppercase', paddingBottom: 6, borderBottom: `1px solid ${palette.border}` }}>
              <span>{col.heading}</span>
              <span style={{ textAlign: 'right' }}>Amount</span>
              <span style={{ textAlign: 'right' }}>/ Key</span>
              <span style={{ textAlign: 'right' }}>%</span>
            </div>
            {col.rows.length === 0 && (
              <div style={{ fontSize: 12.5, color: palette.textMuted, padding: '10px 0' }}>Run the Capital engine to populate {col.heading.toLowerCase()}.</div>
            )}
            {col.rows.map((l, i) => {
              const row = toRow(l, col.heading.toLowerCase() as 'uses' | 'sources');
              const total = !!l.is_total;
              const color = valueColor(row.kind, total, false);
              const pk = (has2(l.amount) && keys && keys > 0 && !total) ? fmtCurrency(l.amount / keys) : (total ? '' : '—');
              const pct = total ? '100.0%' : (has2(l.amount) && col.total ? `${((l.amount / col.total) * 100).toFixed(1)}%` : '—');
              const showDot = row.kind === 'linked' || row.state === 'needs_review';
              return (
                <div
                  key={`${l.label}-${i}`}
                  onClick={(e) => onRowClick(e, row)}
                  style={{ display: 'grid', gridTemplateColumns: suGrid, fontSize: 12.5, padding: '6px 0', cursor: 'pointer', borderBottom: `1px solid ${palette.hairlineRow}`, alignItems: 'center' }}
                >
                  <span style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                    {showDot && <ProvenanceDot state={row.state} size={8} />}
                    <span style={{ color: palette.textSecondary, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{l.label}</span>
                  </span>
                  <span style={{ textAlign: 'right', color, fontWeight: total ? 700 : 400, fontVariantNumeric: 'tabular-nums' }}>{money(l.amount)}</span>
                  <span style={{ textAlign: 'right', color: palette.textMuted, fontVariantNumeric: 'tabular-nums' }}>{pk}</span>
                  <span style={{ textAlign: 'right', color: palette.textMuted, fontVariantNumeric: 'tabular-nums' }}>{pct}</span>
                </div>
              );
            })}
            {col.footnote && (
              <div style={{ fontSize: 11.5, color: palette.textMuted, marginTop: 9, lineHeight: 1.5 }}>{col.footnote}</div>
            )}
          </div>
        ))}
      </div>
    </SectionCard>
  );
}

// ─────────────────────────────────────────────────────────────────────────
// Milestone timeline rail — from GET /deals/{id}/engines/timeline (FON-71).
// ─────────────────────────────────────────────────────────────────────────
function TimelineSectionCard({
  title, timeline, liveMode, holdYears,
}: {
  title: string;
  timeline: TimelineResponse | null;
  liveMode: boolean;
  holdYears: number | undefined;
}) {
  const events = timeline?.events ?? [];
  const pending = !timeline?.close_date;
  const holdCaption = (!pending && timeline?.close_date && timeline?.exit_date)
    ? `${holdYears != null ? `${holdYears}-year hold` : 'Hold'} · ${fmtLongDate(timeline.close_date)} → ${fmtLongDate(timeline.exit_date)}`
    : 'Set the Acquisition Date to populate dates';
  // FON-44 §2 — the same timeline rail Investment renders, so the same basis
  // vocabulary: a milestone that consumes an editable assumption reads 'linked',
  // never 'calculated'. Two tabs showing one endpoint must not disagree.
  const stateForBasis = (basis: string): ValueState =>
    basis === 'assumption' ? 'assumption'
      : basis === 'linked' ? 'linked'
        : basis === 'pending' ? 'awaiting_data' : 'calculated';
  const railCols = `repeat(${Math.max(1, events.length)},minmax(0,1fr))`;

  return (
    <SectionCard title={title} note={holdCaption} bodyStyle={{ padding: '18px 20px' }} data-testid={`overview-section-${slug(title)}`}>
      {events.length === 0 ? (
        <p style={{ fontSize: 12.5, color: palette.textMuted, paddingTop: 10 }}>
          {liveMode ? 'Run the model to build the timeline.' : 'Timeline is available on live deals.'}
        </p>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: railCols, position: 'relative', marginTop: 14 }}>
          <div style={{ position: 'absolute', left: '6%', right: '6%', top: 5, height: 2, background: palette.border }} />
          {events.map((m, i) => (
            <div key={`${m.event}-${i}`} style={{ position: 'relative', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, padding: '0 4px', textAlign: 'center' }}>
              <ProvenanceDot state={stateForBasis(m.basis)} size={12} style={{ boxShadow: '0 0 0 2px #fff, 0 0 0 4px #eae9e4', zIndex: 1 }} />
              <span style={{ fontSize: 12.5, fontWeight: 700, color: palette.ink, fontVariantNumeric: 'tabular-nums' }}>{fmtISODate(m.start ?? m.finish)}</span>
              <span style={{ fontSize: 11.5, color: palette.textSecondary, lineHeight: 1.35 }}>{m.event}</span>
              <span style={{ fontSize: 10.5, color: palette.textFaint }}>{(m.duration_months ?? 0) > 0 ? `${m.duration_months} months` : ''}</span>
            </div>
          ))}
        </div>
      )}
    </SectionCard>
  );
}

// ─── Future P&L summary (FON-41 R-060) ───────────────────────────────────

/** How many projected years the Overview summary shows at most. */
export const FUTURE_PL_YEARS = 5;

/** The row labels the summary prints — exported so a test pins the exact text. */
export const FUTURE_PL_REVENUE_LABEL = 'Total revenue';
export const FUTURE_PL_LINK_LABEL = '→ P&L';

/**
 * One compact card: "Future P&L · Years 1–N" with Total Revenue and NOI
 * (before FF&E reserve) per projected year. Every figure is an engine output —
 * `revenue.years[i].total_revenue`, `expense.years[i].noi_institutional`
 * (the legacy after-reserve `noi` only on a pre-upgrade run, and then the row
 * label says so via `noiBeforeReserveLabel`) — and the heading carries the
 * deal-year span from `revenue.projection_deal_years` (FON-121) when the deal
 * has an acquisition close date. A dash for anything the engines have not emitted;
 * nothing here is a placeholder.
 */
function FuturePLSummaryCard({
  outputs,
  onOpen,
}: {
  outputs: EngineOutputsResponse | null;
  onOpen: () => void;
}) {
  const revYears =
    getEngineField<Array<{ total_revenue?: number | null }>>(outputs, 'revenue', 'years') ?? [];
  const expYears =
    getEngineField<Array<{ noi?: number | null; noi_institutional?: number | null }>>(outputs, 'expense', 'years') ?? [];
  const calendar = asDealYears(getEngineField<unknown>(outputs, 'revenue', 'projection_deal_years'));
  const n = Math.min(FUTURE_PL_YEARS, Math.max(revYears.length, expYears.length));
  const cols = Array.from({ length: n }, (_, i) => i);
  const basisConfirmed = expYears.slice(0, n).some((y) => typeof y?.noi_institutional === 'number');
  const noiLabel = noiBeforeReserveLabel(basisConfirmed);
  const title = n === 0 ? 'Future P&L' : n === 1 ? 'Future P&L · Year 1' : `Future P&L · Years 1–${n}`;

  const num = (v: unknown): number | undefined =>
    typeof v === 'number' && Number.isFinite(v) ? v : undefined;
  // Full dollars with thousands separators — `toLocaleString` never prints
  // scientific notation, and the same string rides the cell's title so the
  // figure is never abbreviated away (FON-41 E-025).
  const money = (v: number | undefined): string =>
    v == null ? '—' : v.toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 });
  const heading = (i: number): string =>
    calendar[i]?.label ? `Year ${i + 1} · ${calendar[i].label}` : `Year ${i + 1}`;

  const th: CSSProperties = {
    fontSize: 10.5, fontWeight: 700, letterSpacing: '.04em', textTransform: 'uppercase',
    color: palette.eyebrow, textAlign: 'right', padding: '9px 14px 7px', whiteSpace: 'nowrap',
    borderBottom: `1px solid ${palette.hairlineSection}`,
  };
  const tdLabel: CSSProperties = { fontSize: 12, color: palette.textSecondary, padding: '8px 18px', whiteSpace: 'nowrap' };
  const tdVal: CSSProperties = {
    fontSize: 12.5, fontWeight: 600, color: palette.ink, textAlign: 'right', padding: '8px 14px',
    fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap',
  };

  return (
    <SectionCard
      variant="title"
      title={title}
      data-testid="overview-future-pl"
      note={
        <button
          type="button"
          onClick={onOpen}
          data-testid="overview-future-pl-link"
          title="Open P&L → Future P&L — the full projected statement these figures summarize"
          style={{ fontSize: 11.5, fontWeight: 600, color: palette.linkBlue, background: 'none', border: 'none', padding: 0, cursor: 'pointer', fontFamily: 'inherit', whiteSpace: 'nowrap' }}
        >
          {FUTURE_PL_LINK_LABEL}
        </button>
      }
    >
      {n === 0 ? (
        <div data-testid="overview-future-pl-empty" style={{ padding: '12px 18px', fontSize: 12, color: palette.textMuted, display: 'flex', alignItems: 'center', gap: 8 }}>
          <ProvenanceDot state="awaiting_data" size={8} />
          <span>
            <span style={{ color: palette.textFaint }}>—</span>{' '}
            Awaiting a model run — Total Revenue and NOI fill in once the revenue and expense engines have run.
          </span>
        </div>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead>
              <tr>
                <th style={{ ...th, textAlign: 'left', padding: '9px 18px 7px' }}>Line</th>
                {cols.map((i) => (
                  <th key={i} style={th} data-testid={`overview-future-pl-col-${i}`}>{heading(i)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr data-testid="overview-future-pl-revenue" style={{ borderBottom: `1px solid ${palette.hairlineRow}` }}>
                <td style={tdLabel}>{FUTURE_PL_REVENUE_LABEL}</td>
                {cols.map((i) => {
                  const v = num(revYears[i]?.total_revenue);
                  return <td key={i} style={{ ...tdVal, color: v == null ? palette.textFaint : palette.ink }} title={v == null ? undefined : money(v)}>{money(v)}</td>;
                })}
              </tr>
              <tr data-testid="overview-future-pl-noi">
                {/* FON-44 / FON-82 — the headline NOI states its basis in plain sight under
                    the label (and on hover); Methodology has the full definition. */}
                <td style={tdLabel} title={NOI_BEFORE_RESERVE_DEFINITION}>
                  {noiLabel}
                  <div data-testid="overview-future-pl-noi-sub" style={{ fontSize: 10.5, color: palette.textMuted, lineHeight: 1.3, marginTop: 1, whiteSpace: 'normal' }}>
                    {NOI_BEFORE_RESERVE_DEFINITION}
                  </div>
                </td>
                {cols.map((i) => {
                  const y = expYears[i];
                  const v = num(y?.noi_institutional) ?? num(y?.noi);
                  return <td key={i} style={{ ...tdVal, color: v == null ? palette.textFaint : palette.ink }} title={v == null ? undefined : money(v)}>{money(v)}</td>;
                })}
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </SectionCard>
  );
}

// ─── Local helpers / style constants ─────────────────────────────────────
// R-051 — the eyebrow over each comparable KPI set (Asking / Bidding).
function PriceSetHeader({ title, detail }: { title: string; detail: string }) {
  return (
    <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, flexWrap: 'wrap' }}>
      <span style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: '.06em', color: palette.eyebrow, textTransform: 'uppercase' }}>{title}</span>
      <span style={{ fontSize: 11, color: palette.textMuted }}>{detail}</span>
    </div>
  );
}

const cardShell: CSSProperties = { background: palette.cardWhite, border: `1px solid ${palette.border}`, borderRadius: 10 };
const profileLabel: CSSProperties = { fontSize: 9.5, fontWeight: 700, letterSpacing: '.06em', color: palette.textMuted, textTransform: 'uppercase' };
const primaryBtn: CSSProperties = { background: palette.inkNavy, color: '#fff', border: 'none', borderRadius: 6, padding: '8px 16px', fontSize: 12.5, fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit' };
const secondaryBtn: CSSProperties = { background: '#fff', border: `1px solid ${palette.disabledBorder}`, color: palette.hoverInk, borderRadius: 6, padding: '8px 16px', fontSize: 12.5, fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit' };

/** R-049 / R-050 — the Investment Profile target labels (exported for tests). */
export const TARGET_LIRR_LABEL = 'Target LIRR (levered IRR)';
export const TARGET_YOC_LABEL = 'Target Stabilized Yield on Cost';

/** A numeric field_overrides entry ({value} envelope or bare scalar) → number | null. */
function numFromOverride(entry: unknown): number | null {
  const raw = entry && typeof entry === 'object' && 'value' in (entry as Record<string, unknown>)
    ? (entry as Record<string, unknown>).value
    : entry;
  const n = typeof raw === 'number' ? raw : typeof raw === 'string' && raw.trim() !== '' ? Number(raw) : NaN;
  return Number.isFinite(n) ? n : null;
}

function has2(v: number | undefined | null): v is number { return v != null && Number.isFinite(v); }

/** Parse a return-profile target string ("8-12%", "18%+") to [lo, hi|null]. */
function parseTarget(target: string | undefined): [number | null, number | null] {
  if (!target) return [null, null];
  const plus = /\+/.test(target);
  const nums = (target.match(/\d+(?:\.\d+)?/g) ?? []).map(Number);
  if (nums.length === 0) return [null, null];
  if (plus || nums.length === 1) return [nums[0], null];
  return [nums[0], nums[1]];
}

/** FON-68 — the explicit action offered for an unset Target Levered IRR:
 *  the band midpoint ("12-18%" → 15) or, for an open band ("18%+"), its
 *  floor. Never applied implicitly. */
function suggestedTarget(target: string | undefined): { pct: number; kind: 'midpoint' | 'floor' } | null {
  const [lo, hi] = parseTarget(target);
  if (lo == null) return null;
  if (hi == null) return { pct: lo, kind: 'floor' };
  return { pct: Math.round(((lo + hi) / 2) * 10) / 10, kind: 'midpoint' };
}

/** FON-68 — benchmark badge. A hurdle is a floor: below it = "Below target";
 *  at or above it = "Within target" up to 200bp over (the same 200bp band the
 *  sensitivity classification uses), beyond that "Above target". */
function benchmarkStatus(target: number | null, calculated: number | null):
  'Within target' | 'Above target' | 'Below target' | 'Pending' | 'No target' {
  if (target == null) return 'No target';
  if (calculated == null || !Number.isFinite(calculated)) return 'Pending';
  if (calculated < target) return 'Below target';
  if (calculated >= target + 0.02) return 'Above target';
  return 'Within target';
}

/** Duration (in months) of the timeline event matching `re`, formatted. */
function timelineDuration(timeline: TimelineResponse | null, re: RegExp): string {
  const e = (timeline?.events ?? []).find((ev) => re.test(ev.event));
  return e && (e.duration_months ?? 0) > 0 ? `${e.duration_months} months` : '—';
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
