/**
 * W5 "price" — the purchase price is an analyst INPUT the model reads, never a
 * figure the model derives. One place for the rules every surface that shows
 * or edits it shares (Overview → Entry Valuation, CAPEX → Deal Summary, and
 * the CAPEX inputs card shown when the capital engine refused to run):
 *
 *  - where the price on screen came from (analyst override > deal record > the
 *    OM's stated asking price — the worker loader's precedence);
 *  - whether the capital engine refused for a missing identity input;
 *  - the Entry Cap Rate, which is DERIVED from the price (Entry NOI ÷ Purchase
 *    Price) and never the other way round. A price is never inferred from a
 *    broker cap rate.
 */
import type { EngineOutputResponse } from '@/lib/api';
import type { ResolvedSource } from '@/lib/hooks/useDealProvenance';
import { noteOf } from '@/lib/overrideNote';
import { isReasonCode, type ReasonCode } from '@/lib/ontology/reasons.generated';

/** The `field_overrides` key the price editor writes (`{value, note}`). */
export const PURCHASE_PRICE_KEY = 'purchase_price';

/** The worker reason code a price-less / key-less deal is refused with. */
export const MISSING_IDENTITY_INPUTS = 'missing_identity_inputs';

/** The one formula the Entry Cap Rate is calculated by. */
export const ENTRY_CAP_FORMULA = 'Entry NOI ÷ Purchase Price';

/** Where the purchase price is entered — the provenance "from" line. */
export const PURCHASE_PRICE_INPUT_FROM = 'Input · Overview / CAPEX';

/** The sources a purchase price may carry, in precedence order. */
export type PurchasePriceSourceId = 'analyst_override' | 'deal_row' | 'om_broker';

export interface PurchasePriceInput {
  /** The price to show / pre-fill, or undefined (rendered "—"). */
  value: number | undefined;
  /** Where it came from; null when there is no price. */
  source: PurchasePriceSourceId | null;
  /** The analyst's justification, on an override. */
  note: string | null;
  /** The OM row behind an `om_broker` price. */
  page: number | null;
  documentId: string | null;
  filename: string | null;
}

const num = (v: unknown): number | undefined =>
  typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : undefined;

/** The scalar behind a `{value, note}` override envelope (or a bare value). */
function overrideValue(entry: unknown): number | undefined {
  if (entry && typeof entry === 'object' && 'value' in entry) {
    return num((entry as { value: unknown }).value);
  }
  return num(entry);
}

/**
 * The purchase price on screen and its source, from what the deal actually
 * carries: the analyst's saved override first (so a just-saved price shows
 * before the re-run lands), then the value the worker's loader resolves today
 * (`assumption_sources`: deal record or the OM's asking price — the value the
 * NEXT run will use, with its own badge and page), then the capital engine's
 * price on the last run with no badge (its source at run time is not known
 * here, and pairing it with today's source could mis-attribute it). Nothing
 * else — no default, no derivation.
 */
export function resolvePurchasePrice({
  overrides,
  enginePrice,
  resolved,
}: {
  overrides: Record<string, unknown> | null | undefined;
  enginePrice: number | undefined;
  resolved: ResolvedSource | null | undefined;
}): PurchasePriceInput {
  const empty: PurchasePriceInput = {
    value: undefined, source: null, note: null, page: null, documentId: null, filename: null,
  };
  const entry = overrides?.[PURCHASE_PRICE_KEY];
  const overridden = overrideValue(entry);
  if (overridden !== undefined) {
    return { ...empty, value: overridden, source: 'analyst_override', note: noteOf(entry) };
  }
  const src = resolved?.source;
  const known: PurchasePriceSourceId | null =
    src === 'deal_row' || src === 'om_broker' ? src : null;
  const current = known ? num(resolved?.value) : undefined;
  if (known && current !== undefined) {
    return {
      ...empty,
      value: current,
      source: known,
      page: known === 'om_broker' ? (resolved?.field?.page ?? null) : null,
      documentId: known === 'om_broker' ? (resolved?.field?.document_id ?? resolved?.docId ?? null) : null,
      filename: known === 'om_broker' ? (resolved?.field?.filename ?? null) : null,
    };
  }
  return enginePrice !== undefined ? { ...empty, value: enginePrice } : empty;
}

/**
 * The identity inputs (`keys` / `purchase_price`) an engine row was refused
 * for, or null when the row did not fail for that reason.
 */
export function missingIdentityInputs(
  row: EngineOutputResponse | null | undefined,
): string[] | null {
  if (!row || row.status !== 'failed') return null;
  const f = row.failure;
  if (!f || f.reason !== MISSING_IDENTITY_INPUTS) return null;
  return Array.isArray(f.missing) ? f.missing : [];
}

/** Parse the analyst's typed price ("36400000", "$36,400,000"); null if not a positive amount. */
export function parsePurchasePrice(s: string): number | null {
  const n = parseFloat(s.replace(/[,$\s]/g, ''));
  return Number.isFinite(n) && n > 0 ? n : null;
}

export type EntryCapRate =
  | { value: number; reason: null; detail: null }
  | { value: undefined; reason: ReasonCode; detail: string };

/**
 * Entry Cap Rate = Entry NOI ÷ Purchase Price — or a dash with the TRUE
 * reason when an input is missing. Never computed the other way round.
 *
 *  - no price → `missing_identity_inputs` (the deal has none to divide by);
 *  - no Entry NOI and the expense engine never ran → `stale_run` (run the
 *    model to compute it);
 *  - no Entry NOI and the expense row failed → that row's own reason;
 *  - otherwise (it completed without a Year-1 NOI) → `engine_skipped`.
 */
/**
 * FON-122 (Sam, 2026-11-23 / 2026-11-26): every deal's entry cap is struck on
 * Year 1 at today's index to the benchmark (no ramp toward the stabilized
 * target), NO closure, NO displacement,
 * NOI before the FF&E reserve on Year 1's cost structure — the expense engine's
 * `run_rate_noi_at_entry` (the name is kept for payload compatibility; a deal
 * none of the three moves reads its own Year 1 there) — never on a closed,
 * displaced or ramped Year 1. Sam's QA: the earlier "undisplaced" Year 1 still
 * carried the ramp (ADR $263 against a T-12 of $233). Beside it the in-place
 * cap: the T-12's own NOI before reserve ÷ price, "—" when the basis statement
 * states none. A closed hotel keeps its refusals: a T-12 that ends more than
 * twelve months before the close is out of date ("n/a" with the dated flag),
 * and with no entry NOI at all it has no entry cap; yield on cost is the measure.
 */
export const NOT_YET_OPEN = 'n/a, not yet open';
/**
 * The entry NOI's basis, in plain sight under every row and tile that carries
 * the entry cap — ONE string on this side (the worker's `labels.ENTRY_NOI_BASIS`
 * is the same words). FON-130 (Sam, 2026-12-17): it used to say "at T-12
 * occupancy and ADR", but what is held is today's INDEX on the benchmark's Year 1
 * level, and a deal with no index holds none. It says only what is true of every
 * deal; the level this deal ran at is the run's own sentence (`entryNoiDisclosureLines`).
 */
export const ENTRY_NOI_BASIS = 'Year 1 with no closure or displacement · before FF&E reserve';
/**
 * Under the Entry Cap row: the formula in brief. The basis sentence itself
 * sits ONCE, on the Entry NOI row above it (review 2026-11-27: the two
 * adjacent rows used to print the same 70-character sentence).
 */
export const ENTRY_CAP_SUB = 'Entry NOI ÷ price';
/**
 * QA round 6 (Sam, 2026-12-11) — ONE name for the entry cap on every surface.
 * The web memo tile and the Overview KPI said "Going-In Cap Rate" / "Going-In
 * Cap" while the PDF and the workbook said "Entry Cap (Year 1, undisplaced)";
 * Sam asked us to pick one. It is the worker's label family (his own term):
 * `labels.ENTRY_CAP_LABEL` is the same words, and `entryCapLabel` below mirrors
 * the worker's chooser `labels.entry_cap_label(inv)` case for case.
 */
export const ENTRY_CAP_LABEL = 'Entry Cap (Year 1, undisplaced)';
/**
 * Review 2026-11-27 — what the entry-cap tile / row says instead when the run
 * published no entry NOI and the cap fell back to the projected Year 1 ÷ price
 * (an open hotel's pre-FON-122 run): the basis above is NOT claimed for it.
 * The worker's `labels.ENTRY_CAP_PROJECTED_SUB` is the same words.
 */
export const ENTRY_CAP_PROJECTED_SUB = 'Projected Year 1 NOI ÷ price · re-run the model for the entry basis';
/**
 * Review 2026-11-27 (nit 4) — what the pair is CALLED on that fallback. The
 * exports label it "Entry NOI (Year 1, undisplaced)" / "Entry Cap (Year 1,
 * undisplaced)"; said about the bare projected Year 1 that is a false claim,
 * so every surface names the figure instead. The worker's
 * `labels.ENTRY_NOI_PROJECTED_LABEL` / `ENTRY_CAP_PROJECTED_LABEL` are the same words.
 */
export const ENTRY_NOI_PROJECTED_LABEL = 'Entry NOI (projected Year 1)';
export const ENTRY_CAP_PROJECTED_LABEL = 'Entry Cap (projected Year 1)';
/** Beside the Entry NOI figure itself on that fallback (the worker's `labels.ENTRY_NOI_PROJECTED_NOTE`). */
export const ENTRY_NOI_PROJECTED_NOTE = 'Projected Year 1 NOI · re-run the model for the entry basis';
/**
 * Fix 2026-11-28 (live walk on deal b67bfdee) — the engine STAMPS the rule the
 * entry NOI was struck under (`expense.run_rate_noi_basis`), and this is the ONE
 * value that earns the basis string above. A run from before the stamp carries
 * `run_rate_noi_at_entry` without it — between 2026-11-24 and 2026-11-28 that
 * field held an undisplaced-but-RAMPED Year 1 — so the field's presence proves
 * nothing about the basis. The worker's `fondok_schemas.entry_basis.ENTRY_NOI_BASIS_STAMP`
 * (a leaf module; re-exported by the worker's export labels) is the same word.
 */
export const ENTRY_NOI_BASIS_STAMP = 'year1_t12_index';
/**
 * What every surface says instead for an UNSTAMPED entry NOI (an earlier run's):
 * what the figure is and the re-run ask — never the basis. The worker's
 * `labels.ENTRY_NOI_EARLIER_RUN_NOTE` / `ENTRY_CAP_EARLIER_RUN_SUB` /
 * `ENTRY_NOI_EARLIER_RUN_LABEL` / `ENTRY_CAP_EARLIER_RUN_LABEL` are the same words.
 */
export const ENTRY_NOI_EARLIER_RUN_NOTE = 'Entry NOI from a model run before the entry basis · re-run the model';
export const ENTRY_CAP_EARLIER_RUN_SUB = 'Entry NOI ÷ price · from a model run before the entry basis · re-run the model';
export const ENTRY_NOI_EARLIER_RUN_LABEL = 'Entry NOI (earlier run)';
export const ENTRY_CAP_EARLIER_RUN_LABEL = 'Entry Cap (earlier run)';
/** Beside an entry cap struck on an earlier run's entry NOI — where `ON_UNDISPLACED_YEAR_ONE` would otherwise go. */
export const ON_EARLIER_RUN = 'from a model run before the entry basis · re-run the model';
/**
 * Which figure the entry NOI on screen is:
 *  - `held_index` — the engine's entry NOI, stamped (`run_rate_noi_basis === ENTRY_NOI_BASIS_STAMP`): the basis may be claimed;
 *  - `earlier_run` — an entry NOI the run published WITHOUT the stamp: an earlier run's, the basis is never claimed;
 *  - `projected` — an open hotel's run that published no entry NOI: the projected Year 1 stands in;
 *  - `closed` — a closed-at-purchase hotel with no entry NOI: the cap is refused, nothing to claim.
 */
export type EntryBasis = 'held_index' | 'earlier_run' | 'projected' | 'closed';

/*
 * THE RULE for the entry NOI and the entry cap, on every surface (2026-11-28) —
 * the mirror of the worker's `labels.ENTRY_BASIS_RULE`, word for word in effect:
 *
 * (a) The FIGURE's label and note describe the figure and come from its basis
 *     (`entryBasis`) whenever the entry NOI is present: `held_index` → "Entry NOI
 *     (Year 1, undisplaced)" + ENTRY_NOI_BASIS; `earlier_run` → "Entry NOI (earlier
 *     run)" + ENTRY_NOI_EARLIER_RUN_NOTE; `projected` → the projected label + note.
 *     A refused cap does NOT change the figure's label or note. With NO figure the
 *     labels are the bare ENTRY_NOI_BARE_LABEL / ENTRY_CAP_BARE_LABEL and the
 *     figure's note is null (`entryNoiNote`).
 * (b) The CAP's sub describes the cap: the refusal reason first (not yet open /
 *     T-12 out of date / no purchase price — `entryCapRefusalDefinition`), else the
 *     fallback sub for `earlier_run` / `projected` (`entryCapFallbackSub`), else the
 *     formula / basis sub (`entryCapSub` does all three). The cap's LABEL follows the
 *     figure's basis.
 * (c) "Not yet open" is said ONLY when there is no entry NOI; a present entry NOI
 *     with no / zero purchase price is `noPrice` ("No purchase price to strike a cap
 *     on"). A T-12 more than twelve months before a closed hotel's close outranks both.
 * (d) The IC memo tile prints "Entry NOI $X" whenever the figure exists, even when
 *     the cap is refused; "See Yield on Cost" alone only when there is no figure.
 */
/** The labels when the run carries NO entry NOI at all (the worker's `ENTRY_NOI_BARE_LABEL` / `ENTRY_CAP_BARE_LABEL`). */
export const ENTRY_NOI_BARE_LABEL = 'Entry NOI';
export const ENTRY_CAP_BARE_LABEL = 'Entry Cap';
/** Why the cap was refused — the cap's sub on every surface (the worker's `labels` strings, same words). */
// QA round 6 — "entry cap", the one name (the worker's `ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION` must stay the same words).
export const ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION = 'The T-12 is out of date for an entry cap';
export const ENTRY_CAP_NOT_YET_OPEN_DEFINITION = 'Closed at purchase: no entry NOI to quote a cap on';
export const ENTRY_CAP_NO_PRICE_DEFINITION = 'No purchase price to strike a cap on';
/** The cap cell for a closed hotel's no-price refusal (the worker's `ENTRY_CAP_NO_PRICE_NA`). */
export const NO_PRICE_NA = 'n/a, no purchase price';
/** Said beside a cap whose entry NOI is NOT the projected Year 1 (a closure, a displacement or the ramp was taken out). */
export const ON_UNDISPLACED_YEAR_ONE = 'on Year 1 without the closure, displacement or ramp';
/** @deprecated the "closing for renovation" wording is retired; the old name maps to the new text. */
export const ON_RUN_RATE_CLOSING = ON_UNDISPLACED_YEAR_ONE;
// QA round 6 review (F6) — one casing on every surface: the worker's `cap_tiles.IN_PLACE_CAP_LABEL`
// / `excel.IN_PLACE_CAP_LABEL` print "In-place Cap (T-12)" beside "Entry Cap (Year 1, undisplaced)".
export const IN_PLACE_CAP_LABEL = 'In-place Cap (T-12)';
export const IN_PLACE_CAP_SUB = 'T-12 NOI before reserve ÷ price';
export const IN_PLACE_CAP_MISSING = 'The basis statement states no twelve-month NOI before reserve (or there is no purchase price) — nothing is derived.';

/** The in-place cap: the T-12's stated NOI before reserve ÷ price; undefined without both. */
export function inPlaceCap(
  t12Ebitda: number | null | undefined,
  price: number | null | undefined,
): number | undefined {
  if (typeof t12Ebitda !== 'number' || !Number.isFinite(t12Ebitda)) return undefined;
  if (price == null || !Number.isFinite(price) || price <= 0) return undefined;
  return t12Ebitda / price;
}
/** Exactly twelve months is still current — the rule is "more than twelve". */
export const T12_MAX_MONTHS_BEFORE_CLOSE = 12;

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/**
 * The dated flag for a T-12 older than a year at the close
 * ("T-12 ends Mar 2025, 14 months before close"); undefined when it is current
 * or either date is unknown. Mirrors the worker's `t12_out_of_date`.
 */
export function t12OutOfDate(
  periodEnd: string | null | undefined,
  monthsBeforeClose: number | null | undefined,
): string | undefined {
  if (typeof monthsBeforeClose !== 'number' || !Number.isFinite(monthsBeforeClose)) return undefined;
  if (monthsBeforeClose <= T12_MAX_MONTHS_BEFORE_CLOSE) return undefined;
  const m = typeof periodEnd === 'string' ? /^(\d{4})-(\d{2})/.exec(periodEnd) : null;
  const month = m ? MONTHS[Number(m[2]) - 1] : undefined;
  const ends = month ? `ends ${month} ${m![1]}` : 'ends';
  return `T-12 ${ends}, ${monthsBeforeClose} months before close`;
}

export interface ClosedAtEntry {
  /** The hotel is closed at purchase. */
  closed: boolean;
  /** Year 1 at today's index (no ramp), no closure, no displacement, before FF&E reserve — the entry NOI the cap is struck on. */
  entryNoi: number | undefined;
  /** Entry NOI ÷ price, when the T-12 is current. */
  cap: number | undefined;
  /** The dated flag when the T-12 ends more than twelve months before the close. */
  outOfDate: string | undefined;
  /** Closed with no entry NOI to quote a cap on (rule c: said only without a figure). */
  notYetOpen: boolean;
  /** An entry NOI with no / zero purchase price to strike it on (rule c). */
  noPrice: boolean;
  /** What prints instead of the cap, when it does not read; undefined when it does. */
  na: string | undefined;
  /** The entry NOI is not the projected Year 1: a closure, a displacement or the penetration ramp was taken out of it — said ONLY of a stamped (`held_index`) entry NOI. */
  normalized: boolean;
  /** Which figure `entryNoi` is (fix 2026-11-28): read from the engine's stamp, never from the figure being present. */
  entryBasis: EntryBasis;
}

/**
 * The entry basis (FON-122). `runRateNoi` is the engine's entry NOI — Year 1 at
 * today's index to the benchmark, unclosed, undisplaced — and is preferred
 * whenever present; a run before this rule
 * published it only for a closed hotel, so an open hotel without it falls back
 * to its own Year 1 on the caller's side (`entryNoi` undefined here). `year1Noi`
 * (the projected Year 1) only says whether the entry NOI was normalized.
 * `runRateBasis` is the engine's `run_rate_noi_basis` stamp (fix 2026-11-28):
 * only `ENTRY_NOI_BASIS_STAMP` makes the entry NOI `held_index`; an entry NOI
 * without it is an earlier run's, and nothing about its basis is claimed —
 * not the basis string, not "normalized".
 */
export function closedAtEntry(
  closedMonths: number | null | undefined,
  runRateNoi: number | null | undefined,
  price: number | null | undefined,
  t12PeriodEnd?: string | null,
  t12MonthsBeforeClose?: number | null,
  year1Noi?: number | null,
  runRateBasis?: string | null,
): ClosedAtEntry {
  const closed = (closedMonths ?? 0) > 0;
  const entryNoi = typeof runRateNoi === 'number' && Number.isFinite(runRateNoi) ? runRateNoi : undefined;
  const outOfDate = closed ? t12OutOfDate(t12PeriodEnd, t12MonthsBeforeClose) : undefined;
  const hasPrice = price != null && Number.isFinite(price) && price > 0;
  const cap = outOfDate === undefined && entryNoi !== undefined && hasPrice ? entryNoi / price : undefined;
  // Rule (c): "not yet open" only without a figure; a figure with no price is its own refusal.
  const notYetOpen = closed && outOfDate === undefined && entryNoi === undefined;
  const noPrice = outOfDate === undefined && entryNoi !== undefined && !hasPrice;
  const na = outOfDate !== undefined ? `n/a, ${outOfDate}` : notYetOpen ? NOT_YET_OPEN : closed && noPrice ? NO_PRICE_NA : undefined;
  const entryBasis: EntryBasis = entryNoi !== undefined
    ? (runRateBasis === ENTRY_NOI_BASIS_STAMP ? 'held_index' : 'earlier_run')
    : closed ? 'closed' : 'projected';
  const normalized = entryNoi !== undefined && entryBasis === 'held_index'
    && (closed || (typeof year1Noi === 'number' && Number.isFinite(year1Noi) && Math.abs(entryNoi - year1Noi) > 0.5));
  return { closed, entryNoi, cap, outOfDate, notYetOpen, noPrice, na, normalized, entryBasis };
}

/**
 * The sentence beside the Entry NOI figure: the basis string for a stamped
 * entry NOI, else what the figure is and the re-run ask; null for a closed
 * hotel with no entry NOI (the row prints "n/a, not yet open" instead).
 */
export function entryNoiNote(atEntry: Pick<ClosedAtEntry, 'entryBasis'>): string | null {
  switch (atEntry.entryBasis) {
    case 'held_index': return ENTRY_NOI_BASIS;
    case 'earlier_run': return ENTRY_NOI_EARLIER_RUN_NOTE;
    case 'projected': return ENTRY_NOI_PROJECTED_NOTE;
    default: return null;
  }
}

/**
 * FON-147 (Sam, 2026-12-17) — the sentence under an Entry NOI ROW: the NOI's own
 * definition, then the basis. The basis string already ends "before FF&E
 * reserve", so the definition's "before the FF&E reserve" is dropped beside it:
 * the line said it twice.
 */
export function entryNoiRowNote(
  atEntry: Pick<ClosedAtEntry, 'entryBasis'>,
  noiDefinition: string | null,
  separator = ' · ',
): string | null {
  const basis = entryNoiNote(atEntry);
  const definition = noiDefinition && basis && /before (the )?FF&E reserve/i.test(basis)
    ? noiDefinition.replace(/,?\s*before (the )?FF&E reserve/i, '')
    : noiDefinition;
  return [definition, basis].filter(Boolean).join(separator) || null;
}

/**
 * FON-130 — the engine's own sentences on why the entry NOI is not the T-12's
 * (`expense.entry_noi_disclosures`) and where the T-12's lines do not foot to its
 * stated NOI (`expense.t12_noi_disclosure`), as labelled lines. The entry ones only
 * beside a stamped entry NOI. Mirrors the worker's `cap_tiles.cap_disclosures`.
 */
export function entryNoiDisclosureLines(run: {
  basisStamp?: string | null;
  entryNoi?: number | null;
  entrySentences?: unknown;
  t12Sentence?: unknown;
  t12Noi?: number | null;
}): { label: string; text: string }[] {
  const out: { label: string; text: string }[] = [];
  const entry = Array.isArray(run.entrySentences)
    ? run.entrySentences.filter((s): s is string => typeof s === 'string' && s !== '')
    : [];
  if (entry.length && run.basisStamp === ENTRY_NOI_BASIS_STAMP && run.entryNoi != null) {
    out.push({ label: 'Entry NOI', text: `${entry.join('. ')}.` });
  }
  if (typeof run.t12Sentence === 'string' && run.t12Sentence && run.t12Noi != null) {
    out.push({ label: 'T-12 NOI', text: `${run.t12Sentence}.` });
  }
  return out;
}

/**
 * FON-147 — the CAPEX Acquisition formula strip. The price is an input and the
 * cap is calculated from it (never the other way round), on the SAME entry NOI
 * the cap above it was struck on — it used to print the projected Year 1's NOI
 * beside that cap, so the line did not divide. Undefined unless all three print.
 */
export function entryCapFormulaLine(
  entryNoi: number | null | undefined,
  price: number | null | undefined,
  cap: number | null | undefined,
  fmt: { currency: (v: number) => string; pct: (v: number) => string },
): string | undefined {
  const ok = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v);
  if (!ok(entryNoi) || !ok(price) || price <= 0 || !ok(cap)) return undefined;
  return `Entry NOI ${fmt.currency(entryNoi)} ÷ Purchase Price ${fmt.currency(price)} → Entry Cap ${fmt.pct(cap)}`;
}

/**
 * Rule (b), first clause: why the cap was refused, as its sub prints it; null
 * when nothing refused it.
 */
export function entryCapRefusalDefinition(atEntry: Pick<ClosedAtEntry, 'outOfDate' | 'notYetOpen' | 'noPrice'>): string | null {
  if (atEntry.outOfDate !== undefined) return ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION;
  if (atEntry.notYetOpen) return ENTRY_CAP_NOT_YET_OPEN_DEFINITION;
  if (atEntry.noPrice) return ENTRY_CAP_NO_PRICE_DEFINITION;
  return null;
}

/**
 * Rule (b), second clause: the cap's sub when it is on the bare projected Year 1
 * or an earlier run's unstamped entry NOI; null otherwise.
 */
export function entryCapFallbackSub(atEntry: Pick<ClosedAtEntry, 'entryBasis'>): string | null {
  switch (atEntry.entryBasis) {
    case 'earlier_run': return ENTRY_CAP_EARLIER_RUN_SUB;
    case 'projected': return ENTRY_CAP_PROJECTED_SUB;
    default: return null;
  }
}

/** Rule (b) in one call: the refusal, else the fallback, else null (the caller's own formula / basis sub). */
export function entryCapSub(atEntry: Pick<ClosedAtEntry, 'entryBasis' | 'outOfDate' | 'notYetOpen' | 'noPrice'>): string | null {
  return entryCapRefusalDefinition(atEntry) ?? entryCapFallbackSub(atEntry);
}

/** Rule (a): what the Entry Cap popover calls its Entry NOI input — the figure's own label; bare without a figure. */
export function entryNoiInputLabel(atEntry: Pick<ClosedAtEntry, 'entryBasis'>): string {
  switch (atEntry.entryBasis) {
    case 'earlier_run': return ENTRY_NOI_EARLIER_RUN_LABEL;
    case 'projected': return ENTRY_NOI_PROJECTED_LABEL;
    case 'held_index': return 'Entry NOI';
    default: return ENTRY_NOI_BARE_LABEL;
  }
}

/**
 * Rule (b): the cap's LABEL follows the figure's basis — the mirror of the
 * worker's `labels.entry_cap_label(inv)` (QA round 6, Sam 2026-12-11), case for
 * case: `held_index` (the worker's `run_rate`) → ENTRY_CAP_LABEL; `projected` →
 * ENTRY_CAP_PROJECTED_LABEL; `earlier_run` → ENTRY_CAP_EARLIER_RUN_LABEL; no
 * figure at all (`closed`) → the bare ENTRY_CAP_BARE_LABEL. The memo tile, the
 * memo's Capitalization row and the Overview KPI tile all print this, so the web
 * names the cap exactly as the PDF and the workbook do.
 */
export function entryCapLabel(atEntry: Pick<ClosedAtEntry, 'entryBasis'>): string {
  switch (atEntry.entryBasis) {
    case 'held_index': return ENTRY_CAP_LABEL;
    case 'projected': return ENTRY_CAP_PROJECTED_LABEL;
    case 'earlier_run': return ENTRY_CAP_EARLIER_RUN_LABEL;
    default: return ENTRY_CAP_BARE_LABEL;
  }
}

export function entryCapRate(
  entryNoi: number | undefined,
  price: number | undefined,
  expenseRow?: EngineOutputResponse | null,
): EntryCapRate {
  if (price === undefined || !Number.isFinite(price) || price <= 0) {
    return {
      value: undefined,
      reason: 'missing_identity_inputs',
      detail: 'No purchase price — enter it on the Overview or CAPEX tab.',
    };
  }
  if (entryNoi !== undefined && Number.isFinite(entryNoi)) {
    return { value: entryNoi / price, reason: null, detail: null };
  }
  if (!expenseRow) {
    return {
      value: undefined,
      reason: 'stale_run',
      detail: 'The model has not run on this deal yet — run it to compute the Entry NOI.',
    };
  }
  if (expenseRow.status === 'failed') {
    const r = expenseRow.failure?.reason;
    return {
      value: undefined,
      reason: isReasonCode(r) ? r : 'engine_skipped',
      detail: expenseRow.failure?.message ?? expenseRow.error ?? 'The P&L (expense) engine did not complete.',
    };
  }
  return {
    value: undefined,
    reason: 'engine_skipped',
    detail: 'No Entry NOI — the P&L engine produced no Year-1 NOI.',
  };
}
