/**
 * Index Analysis model (FON-94 / FON-95) — the pure functions behind the
 * tables, exercised without rendering: column derivation with and without a
 * close date, the Market series placed by CBRE's own calendar year, the
 * comp set never re-scaled off the subject, fair share with the subject in
 * the denominator, and the signed / at-target revenue opportunity.
 */
import { describe, it, expect } from 'vitest';
import type { EngineOutputsResponse, HistoricalBaselineResponse } from '@/lib/api';
import {
  buildCompSeries,
  compGrownLabel,
  compSetKeys,
  buildMarketSeries,
  buildSubjectSeries,
  computePenetration,
  COMP_FORECAST_GROWN_LABEL,
  COMP_FORECAST_MARKET_LABEL,
  COMP_FORECAST_MIXED_LABEL,
  COMP_FORECAST_NONE_REASON,
  daysForColumn,
  daysForTtmWindow,
  deriveIndexColumns,
  emptySeries,
  indexSeriesInputs,
  indexSeriesSpan,
  MARKET_FORECAST_NONE_REASON,
  MARKET_FORECAST_UNPLACED_REASON,
  targetForColumn,
  ttmAnchorIndex,
  ttmColumnFor,
  ttmColumnLabel,
  type IaColumns,
  type StrTrendAPI,
} from '@/components/project/pl/indexAnalysisModel';
import { seriesSpanLabel, ttmWindowStartYear, type IaColumn } from '@/components/project/pl/indexAnalysisModel';
import type { DealYearSpan } from '@/lib/dealYears';
import { calDealYears } from './fixtures/dealYears';

const labels = (c: IaColumns) => c.columns.map((x) => x.label);

/** FON-121 — Oct–Sep deal years (a 30 Sep close), e.g. octDealYears(2025, 2) →
 *  "Oct 2025–Sep 2026", "Oct 2026–Sep 2027". */
const octDealYears = (firstOct: number, count: number) =>
  Array.from({ length: count }, (_, i) => {
    const c = firstOct + i;
    return {
      year: i + 1, start: `${c}-10-01`, end: `${c + 1}-09-30`, label: `Oct ${c}–Sep ${c + 1}`,
      calendar_months: [{ calendar_year: c, months: 3 }, { calendar_year: c + 1, months: 9 }], days: 365,
    };
  });

describe('deriveIndexColumns (FON-94)', () => {
  it('with a calendar: six historical years then exactly the engine horizon', () => {
    const c = deriveIndexColumns({ dealYears: calDealYears([2025, 2026, 2027, 2028, 2029]), forecastCount: 5, documentYears: [2019, 2024] });
    expect(c.hasCalendar).toBe(true);
    expect(labels(c)).toEqual(['2019', '2020', '2021', '2022', '2023', '2024', 'Jan–Dec 2025', 'Jan–Dec 2026', 'Jan–Dec 2027', 'Jan–Dec 2028', 'Jan–Dec 2029']);
    expect(c.firstForecastIndex).toBe(6);
    expect(c.columns[6]).toMatchObject({ kind: 'forecast', ordinal: 1, calendarYear: 2025 });
    expect(c.columns[10]).toMatchObject({ kind: 'forecast', ordinal: 5, calendarYear: 2029 });
    // Document years are ignored when the calendar is known — the columns
    // are the close calendar, not the documents'.
  });

  it('a calendar shorter than the horizon is not extrapolated — the unlabeled years are "Year N" with no calendar year', () => {
    const c = deriveIndexColumns({ dealYears: calDealYears([2025, 2026]), forecastCount: 4, documentYears: [] });
    expect(labels(c)).toEqual(['2019', '2020', '2021', '2022', '2023', '2024', 'Jan–Dec 2025', 'Jan–Dec 2026', 'Year 3', 'Year 4']);
    const forecast = c.columns.filter((x) => x.kind === 'forecast');
    expect(forecast.map((x) => x.calendarYear)).toEqual([2025, 2026, null, null]);
    expect(forecast.map((x) => x.ordinal)).toEqual([1, 2, 3, 4]);
    expect(c.hasCalendar).toBe(true);
    // Forecast columns always use the model's flat year, labelled or not.
    expect(daysForColumn(forecast[3])).toBe(365);
  });

  it('a December close moves Year 1 to the next calendar year — the columns follow', () => {
    const c = deriveIndexColumns({ dealYears: calDealYears([2026, 2027]), forecastCount: 2, documentYears: [] });
    expect(labels(c)).toEqual(['2020', '2021', '2022', '2023', '2024', '2025', 'Jan–Dec 2026', 'Jan–Dec 2027']);
  });

  it('FON-121 — a 30 Sep close: forecast columns are the Oct–Sep deal years, keyed to no single calendar year', () => {
    const oct = [2025, 2026].map((c, i) => ({
      year: i + 1, start: `${c}-10-01`, end: `${c + 1}-09-30`, label: `Oct ${c}–Sep ${c + 1}`,
      calendar_months: [{ calendar_year: c, months: 3 }, { calendar_year: c + 1, months: 9 }], days: 365,
    }));
    const c = deriveIndexColumns({ dealYears: oct, forecastCount: 2, documentYears: [] });
    expect(labels(c)).toEqual(['2019', '2020', '2021', '2022', '2023', '2024', 'Oct 2025–Sep 2026', 'Oct 2026–Sep 2027']);
    const forecast = c.columns.filter((x) => x.kind === 'forecast');
    expect(forecast.map((x) => x.calendarYear)).toEqual([null, null]);
    expect(forecast[0].dealYear?.label).toBe('Oct 2025–Sep 2026');
  });

  it('without a close date: document years as history, ordinals as forecast, no guessed year', () => {
    const c = deriveIndexColumns({ dealYears: calDealYears([]), forecastCount: 3, documentYears: [2024, 2022, 2023, 2022] });
    expect(c.hasCalendar).toBe(false);
    expect(labels(c)).toEqual(['2022', '2023', '2024', 'Year 1', 'Year 2', 'Year 3']);
    expect(c.columns[3]).toMatchObject({ kind: 'forecast', ordinal: 1, calendarYear: null });
    expect(c.firstForecastIndex).toBe(3);
  });

  it('without a close date and more than six document years, keeps the latest six', () => {
    const c = deriveIndexColumns({ dealYears: calDealYears(null), forecastCount: 1, documentYears: [2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023] });
    expect(labels(c)).toEqual(['2018', '2019', '2020', '2021', '2022', '2023', 'Year 1']);
  });

  it('without any document year, the STR TTM comp anchor still gets one labelled column', () => {
    const c = deriveIndexColumns({ dealYears: calDealYears(undefined), forecastCount: 2, documentYears: [], hasStrTtm: true });
    expect(labels(c)).toEqual(['STR TTM', 'Year 1', 'Year 2']);
    expect(c.columns[0].calendarYear).toBeNull();
  });

  it('no engine run at all: history only, firstForecastIndex = length', () => {
    const c = deriveIndexColumns({ dealYears: calDealYears([]), forecastCount: 0, documentYears: [2023] });
    expect(labels(c)).toEqual(['2023']);
    expect(c.firstForecastIndex).toBe(1);
  });

  it('forecast columns use the engine’s 365-day year; historical columns their real day count', () => {
    const c = deriveIndexColumns({ dealYears: calDealYears([2025]), forecastCount: 1, documentYears: [] });
    const by = Object.fromEntries(c.columns.map((x) => [x.label, daysForColumn(x)]));
    expect(by['2024']).toBe(366);
    expect(by['2023']).toBe(365);
    expect(by['Jan–Dec 2025']).toBe(365);
  });
});

// ─────────────── Sam QA (2026-11-23, deal b67bfdee) — the STR TTM column ───────────────
// "the comp set's TTM May 2025 actual sits under a '2024' column header."

describe('deriveIndexColumns — the STR TTM window gets its own column when it ends outside the last historical year', () => {
  const STR_MAY_2025: StrTrendAPI = {
    subject_occupancy_pct: 0.716,
    subject_adr_usd: 288,
    subject_revpar_usd: 206.2,
    mpi_occupancy_index: 103.2,
    ari_adr_index: 94.2,
    rgi_revpar_index: 97.2,
    ttm_period_end: '2025-05',
    ttm_doc_name: 'STR Trend May 2025.xlsx',
    doc_name: 'STR Trend May 2025.xlsx',
    compset: [{ name: 'A', keys: 61 }],
    subject_annual: [{ calendar_year: 2024, occupancy_pct: 70.1, adr_usd: 275, page: 3 }],
  };
  const MARKET_HISTORY = [
    { calendar_year: 2024, period: 'annual' as const, segment: null, occupancy_pct: 0.7, adr_usd: 231, doc_type: 'MARKET_STUDY', doc_name: 'Study.pdf', page: 12 },
    { period: 'ttm' as const, segment: null, occupancy_pct: 71, adr_usd: 240, doc_type: 'STR_TREND', doc_name: 'STR Trend May 2025.xlsx' },
  ];

  it('close 30 Sep 2025 + STR TTM to May 2025 → a "TTM May 2025" column between 2024 and Year 1; 2024 keeps the calendar-year actuals', () => {
    const cols = deriveIndexColumns({ dealYears: octDealYears(2025, 2), forecastCount: 2, documentYears: [], hasStrTtm: true, strTtmPeriodEnd: '2025-05' });
    expect(labels(cols)).toEqual(['2019', '2020', '2021', '2022', '2023', '2024', 'TTM May 2025', 'Oct 2025–Sep 2026', 'Oct 2026–Sep 2027']);
    expect(cols.firstForecastIndex).toBe(7);
    const ttm = cols.columns[6];
    expect(ttm).toMatchObject({ key: 'h-ttm', kind: 'historical', calendarYear: null, ordinal: null, label: 'TTM May 2025', ttmPeriodEnd: '2025-05' });
    expect(ttmAnchorIndex(cols)).toBe(6);
    // Jun 2024–May 2025 holds no 29 February.
    expect(daysForColumn(ttm)).toBe(365);
    expect(cols.columns[7]).toMatchObject({ kind: 'forecast', ordinal: 1, label: 'Oct 2025–Sep 2026' });

    // Comp set: the TTM blend anchors the TTM column, not 2024.
    const comp = buildCompSeries(cols, STR_MAY_2025);
    expect(comp.anchorIndex).toBe(6);
    expect(comp.series.occupancy[6]).toBeCloseTo(0.716 / 1.032, 6);
    expect(comp.series.adr[6]).toBeCloseTo(288 / 0.942, 6);
    expect(comp.sources[6]).toMatchObject({ kind: 'str_ttm', basis: 'actual', basisLabel: 'Actual · STR TTM May 2025 · STR Trend May 2025.xlsx' });
    expect(comp.series.adr[5]).toBeNull(); // 2024 — STR publishes no calendar-year comp set
    expect(comp.sources[5]).toBeNull();

    // Market: the 2024 market-study actual stays in 2024; the STR market TTM row anchors the TTM column.
    const market = buildMarketSeries(cols, { deal_id: 'd', market_history: MARKET_HISTORY });
    expect(market.series.adr[5]).toBe(231);
    expect(market.sources[5]?.detail).toMatch(/actual, 2024/);
    expect(market.series.adr[6]).toBe(240);
    expect(market.series.occupancy[6]).toBeCloseTo(0.71, 9);
    expect(market.sources[6]?.detail).toMatch(/trailing twelve months/);

    // Subject: 2024 is the STR annual actual; the TTM column is the subject's own STR TTM.
    const subject = buildSubjectSeries(cols, outputsOf([{ occupancy: 0.72, adr: 295 }, { occupancy: 0.73, adr: 305 }]), null, STR_MAY_2025);
    expect(subject.series.adr[5]).toBe(275);
    expect(subject.sources[5]?.kind).toBe('str_annual');
    expect(subject.series.adr[6]).toBe(288);
    expect(subject.series.occupancy[6]).toBeCloseTo(0.716, 9);
    expect(subject.series.revpar[6]).toBeCloseTo(206.2, 9);
    expect(subject.sources[6]).toMatchObject({ kind: 'str_ttm', label: 'STR TTM', basis: 'actual', basisLabel: 'Actual · STR TTM May 2025 · STR Trend May 2025.xlsx' });
    expect(subject.series.adr[7]).toBe(295); // Year 1 ← revenue.years[0]
    // The boundary step from the TTM column to Year 1 is refused and names the TTM basis.
    expect(subject.boundary.comparable).toBe(false);
    if (!subject.boundary.comparable) {
      expect(subject.boundary.note).toMatch(/the TTM May 2025 column is the STR trailing-twelve-month actual while Oct 2025–Sep 2026 is the model's Base Year/);
    }

    // Penetration: the published indices sit in the TTM column; 2024 is "—" (no comp set that year).
    const rows = computePenetration({
      cols, subject: subject.series, comp: comp.series, market: market.series,
      indices: { mpi: 103.2, ari: 94.2, rgi: 97.2 }, subjectKeys: 132, compKeys: 61, targets: null,
    });
    const mpi = rows.find((r) => r.key === 'mpi')!;
    expect(mpi.cells[6].text).toBe('103.2');
    expect(mpi.cells[5].text).toBe('—');
    const occVar = rows.find((r) => r.key === 'occ-var')!;
    expect(occVar.cells[6].value).toBeCloseTo((0.716 - 0.716 / 1.032) * 100, 9);
    expect(occVar.cells[5].text).toBe('—');
    // Fair-share rooms revenue on the TTM column uses the window's own day count.
    expect(rows.find((r) => r.key === 'fair-share-rev')!.cells[6].trace).toMatch(/132 × 365 days/);
  });

  it('close 30 Sep 2025 + STR TTM to Dec 2024 → no extra column; the TTM anchors 2024 as before', () => {
    const cols = deriveIndexColumns({ dealYears: octDealYears(2025, 2), forecastCount: 2, documentYears: [], hasStrTtm: true, strTtmPeriodEnd: '2024-12' });
    expect(labels(cols)).toEqual(['2019', '2020', '2021', '2022', '2023', '2024', 'Oct 2025–Sep 2026', 'Oct 2026–Sep 2027']);
    expect(cols.firstForecastIndex).toBe(6);
    expect(ttmAnchorIndex(cols)).toBe(5);
    const str = { ...STR_MAY_2025, ttm_period_end: '2024-12' };
    const comp = buildCompSeries(cols, str);
    expect(comp.anchorIndex).toBe(5);
    expect(comp.series.adr[5]).toBeCloseTo(288 / 0.942, 6);
    expect(comp.sources[5]?.basisLabel).toBe('Actual · STR TTM Dec 2024 · STR Trend May 2025.xlsx');
    const market = buildMarketSeries(cols, { deal_id: 'd', market_history: MARKET_HISTORY });
    expect(market.series.adr[5]).toBe(231); // the calendar-year actual wins the 2024 cell
    expect(market.sources[5]?.kind).toBe('market_actual');
    // The subject's 2024 column stays the STR annual actual (no dedicated TTM column to fill).
    const subject = buildSubjectSeries(cols, null, null, str);
    expect(subject.series.adr[5]).toBe(275);
    expect(subject.sources[5]?.kind).toBe('str_annual');
  });

  it('with no close date the "STR TTM" column is unchanged, whatever the period end', () => {
    const c = deriveIndexColumns({ dealYears: [], forecastCount: 2, documentYears: [], hasStrTtm: true, strTtmPeriodEnd: '2025-05' });
    expect(labels(c)).toEqual(['STR TTM', 'Year 1', 'Year 2']);
    expect(c.columns[0]).toMatchObject({ key: 'h-ttm', calendarYear: null, label: 'STR TTM' });
    expect(c.columns[0].ttmPeriodEnd).toBeUndefined();
    expect(ttmAnchorIndex(c)).toBe(0);
    const withDocs = deriveIndexColumns({ dealYears: null, forecastCount: 1, documentYears: [2023, 2024], hasStrTtm: true, strTtmPeriodEnd: '2025-05' });
    expect(labels(withDocs)).toEqual(['2023', '2024', 'Year 1']);
  });

  it('an unknown period end inserts nothing — a period is never invented', () => {
    for (const end of [null, undefined, '', 'May 2025', 'TTM']) {
      const c = deriveIndexColumns({ dealYears: octDealYears(2025, 1), forecastCount: 1, documentYears: [], hasStrTtm: true, strTtmPeriodEnd: end });
      expect(labels(c)).toEqual(['2019', '2020', '2021', '2022', '2023', '2024', 'Oct 2025–Sep 2026']);
    }
    expect(ttmColumnFor(null, 2024)).toBeNull();
    expect(ttmColumnFor('2024-07', 2024)).toBeNull(); // inside the last historical year
    expect(ttmColumnFor('2025-05', 2024)?.label).toBe('TTM May 2025');
    expect(ttmColumnFor('2025-05-31', 2024)?.label).toBe('TTM May 2025');
    // A window ending BEFORE the last historical year is not a 2024 figure either.
    expect(ttmColumnFor('2023-11', 2024)?.label).toBe('TTM Nov 2023');
    expect(ttmColumnLabel('2025-05')).toBe('TTM May 2025');
    expect(ttmColumnLabel(null)).toBeNull();
  });

  it('the TTM column counts the days of its own window', () => {
    expect(daysForTtmWindow('2025-05')).toBe(365); // Jun 2024–May 2025
    expect(daysForTtmWindow('2024-05')).toBe(366); // Jun 2023–May 2024 holds 29 Feb 2024
    expect(daysForTtmWindow('2025-01')).toBe(366); // Feb 2024–Jan 2025 holds 29 Feb 2024
    expect(daysForTtmWindow('2024-01')).toBe(365); // Feb 2023–Jan 2024
    expect(daysForTtmWindow('2024')).toBe(365);
    expect(daysForTtmWindow(null)).toBe(365);
  });
});

const cols2025 = deriveIndexColumns({ dealYears: calDealYears([2025, 2026, 2027]), forecastCount: 3, documentYears: [] });

const STR: StrTrendAPI = {
  subject_occupancy_pct: 0.716,
  subject_adr_usd: 288,
  subject_revpar_usd: 206.2,
  mpi_occupancy_index: 103.2,
  ari_adr_index: 94.2,
  rgi_revpar_index: 97.2,
  report_month: '2025-05',
  compset: [{ name: 'A', keys: 61 }],
};

describe('buildCompSeries (FON-95)', () => {
  it('anchors the STR TTM blend on the last historical column and leaves every forecast cell null', () => {
    const r = buildCompSeries(cols2025, STR);
    expect(r.anchorIndex).toBe(5);
    expect(r.series.occupancy[5]).toBeCloseTo(0.716 / 1.032, 6);
    expect(r.series.adr[5]).toBeCloseTo(288 / 0.942, 6);
    expect(r.series.revpar[5]).toBeCloseTo(206.2 / 0.972, 6);
    expect(r.sources[5]?.kind).toBe('str_ttm');
    expect(r.sources[5]?.detail).toMatch(/TTM to 2025-05/);
    for (const k of [6, 7, 8]) {
      expect(r.series.occupancy[k]).toBeNull();
      expect(r.series.adr[k]).toBeNull();
      expect(r.series.revpar[k]).toBeNull();
    }
    expect(r.forecastReason).toBe(COMP_FORECAST_NONE_REASON);
    // Prior-year comp history is not published either.
    expect(r.series.adr.slice(0, 5).every((v) => v == null)).toBe(true);
  });
});

describe('buildMarketSeries (FON-95)', () => {
  it('places CBRE forecast years by their calendar year, with doc + page provenance', () => {
    const r = buildMarketSeries(cols2025, {
      deal_id: 'd',
      cbre_horizons: {
        submarket: 'Miami Beach',
        doc_name: 'Horizons.xlsx',
        years: [
          // Year 1 of a 2026-vintage report is 2026 — NOT the first forecast column.
          { year_index: 1, calendar_year: 2026, occupancy_pct: 72, adr_usd: 300, revpar_usd: 216, revpar_growth_pct: null, page: 4 },
          { year_index: 2, calendar_year: 2027, occupancy_pct: 73, adr_usd: 312, revpar_usd: null, revpar_growth_pct: null, page: 5 },
          // Beyond the model horizon — never shown.
          { year_index: 3, calendar_year: 2028, occupancy_pct: 74, adr_usd: 320, revpar_usd: 236.8, revpar_growth_pct: null, page: 5 },
        ],
      },
    });
    expect(r.series.adr[6]).toBeNull(); // 2025
    expect(r.series.adr[7]).toBe(300); // 2026
    expect(r.series.occupancy[7]).toBeCloseTo(0.72, 9);
    expect(r.series.revpar[8]).toBeCloseTo(0.73 * 312, 6); // derived occ × ADR when RevPAR is absent
    expect(r.sources[7]?.kind).toBe('cbre_forecast');
    expect(r.sources[7]?.detail).toMatch(/forecast year 1 = 2026, Miami Beach — Horizons\.xlsx, p\.4/);
    expect(r.forecastProvenance).toBe('CBRE Horizons — Miami Beach (Horizons.xlsx, p.4, 5)');
    expect(r.forecastReason).toBeNull();
    expect(r.series.adr).toHaveLength(9);
  });

  it('refuses to place CBRE years without a calendar year', () => {
    const r = buildMarketSeries(cols2025, {
      deal_id: 'd',
      cbre_horizons: { years: [{ year_index: 1, occupancy_pct: 72, adr_usd: 300, revpar_usd: 216, revpar_growth_pct: null }] },
    });
    expect(r.series.adr.every((v) => v == null)).toBe(true);
    expect(r.forecastReason).toBe(MARKET_FORECAST_UNPLACED_REASON);
    expect(r.forecastProvenance).toBeNull();
  });

  it('with no CBRE report the forecast half is blank with the reason', () => {
    const r = buildMarketSeries(cols2025, { deal_id: 'd' });
    expect(r.forecastReason).toBe(MARKET_FORECAST_NONE_REASON);
  });

  it('historical half: market-wide actuals by calendar year win over a segment; TTM anchors the last column', () => {
    const r = buildMarketSeries(cols2025, {
      deal_id: 'd',
      market_history: [
        { calendar_year: 2023, period: 'annual', segment: null, occupancy_pct: 0.7, adr_usd: 231, doc_type: 'MARKET_STUDY', doc_name: 'Study.pdf', page: 12, fields: ['market_study.trend.2023.adr_usd'] },
        { calendar_year: 2023, period: 'annual', segment: 'luxury', occupancy_pct: 0.8, adr_usd: 500, doc_type: 'STR_TREND' },
        { period: 'ttm', segment: null, occupancy_pct: 71, doc_type: 'STR_TREND', doc_name: 'STR.xlsx', fields: ['ttm_performance.market.occupancy_pct_ttm'] },
      ],
    });
    expect(r.segment).toBeNull();
    expect(r.series.adr[4]).toBe(231); // 2023, market-wide — not the luxury segment
    expect(r.series.occupancy[4]).toBeCloseTo(0.7, 9);
    expect(r.series.revpar[4]).toBeCloseTo(0.7 * 231, 6);
    expect(r.series.occupancy[5]).toBeCloseTo(0.71, 9); // TTM on the 2024 anchor
    expect(r.sources[5]?.detail).toMatch(/trailing twelve months/);
    expect(r.sources[4]?.detail).toMatch(/Study\.pdf, p\.12/);
  });

  it('with only segment rows, reads the single segment and names it', () => {
    const r = buildMarketSeries(cols2025, {
      deal_id: 'd',
      market_history: [{ calendar_year: 2024, period: 'annual', segment: 'upper_upscale', adr_usd: 240, doc_type: 'STR_TREND' }],
    });
    expect(r.segment).toBe('upper_upscale');
    expect(r.series.adr[5]).toBe(240);
    expect(r.sources[5]?.detail).toMatch(/upper upscale segment actual, 2024/);
  });

  it('a reported actual in a historical column is never overwritten by a CBRE forecast for that year', () => {
    const r = buildMarketSeries(cols2025, {
      deal_id: 'd',
      market_history: [{ calendar_year: 2024, period: 'annual', segment: null, adr_usd: 240, doc_type: 'MARKET_STUDY' }],
      cbre_horizons: { years: [{ year_index: 1, calendar_year: 2024, occupancy_pct: 72, adr_usd: 300, revpar_usd: 216, revpar_growth_pct: null }] },
    });
    expect(r.series.adr[5]).toBe(240);
    expect(r.sources[5]?.kind).toBe('market_actual');
  });
});

function baselineOf(rows: { fiscal_year: number; occupancy: number | null; adr: number | null }[]): HistoricalBaselineResponse {
  return { deal_id: 'd', years: rows.map((r) => ({ ...r, revpar: null })), gaps: [], look_back_years: 5, coverage_pct: 1, walk: [] } as unknown as HistoricalBaselineResponse;
}
function outputsOf(years: { occupancy: number; adr: number }[]): EngineOutputsResponse {
  return {
    deal_id: 'd',
    engines: { revenue: { outputs: { years: years.map((y, i) => ({ year: i + 1, ...y, revpar: y.occupancy * y.adr })) } } },
  } as unknown as EngineOutputsResponse;
}

describe('buildSubjectSeries (FON-95 — STR annual before P&L fiscal year)', () => {
  it('fills history from STR annual first, P&L fiscal year second, and forecast from the engine ordinal', () => {
    const r = buildSubjectSeries(
      cols2025,
      outputsOf([{ occupancy: 0.716, adr: 288 }, { occupancy: 0.72, adr: 300 }, { occupancy: 0.73, adr: 312 }]),
      baselineOf([{ fiscal_year: 2023, occupancy: 0.63, adr: 245 }, { fiscal_year: 2024, occupancy: 0.64, adr: 250 }]),
      { ...STR, doc_name: 'STR.xlsx', subject_annual: [{ calendar_year: 2024, occupancy_pct: 70.1, adr_usd: 275, page: 3 }] },
    );
    expect(r.series.adr[4]).toBe(245); // 2023 ← P&L
    expect(r.sources[4]?.kind).toBe('pnl_fiscal_year');
    expect(r.series.adr[5]).toBe(275); // 2024 ← STR annual wins
    expect(r.series.occupancy[5]).toBeCloseTo(0.701, 9);
    expect(r.sources[5]).toMatchObject({ kind: 'str_annual', label: 'STR annual' });
    expect(r.sources[5]?.detail).toMatch(/STR\.xlsx, p\.3/);
    expect(r.series.adr[6]).toBe(288); // Year 1 = 2025 ← revenue.years[0]
    expect(r.sources[6]).toMatchObject({ kind: 'engine', yearIndex: 0, label: 'Model Y1' });
    expect(r.series.adr[8]).toBe(312);
    expect(r.sources[8]).toMatchObject({ kind: 'engine', yearIndex: 2 });
    // The boundary is refused: the 2024 actual is an STR calendar year, 2025 the TTM-based Base Year.
    expect(r.boundary.comparable).toBe(false);
    if (!r.boundary.comparable) expect(r.boundary.note).toMatch(/the 2024 column is the STR calendar-year actual while Jan–Dec 2025 is the model's Base Year/);
  });

  it('with no historical actual next to Year 1 the boundary is simply comparable (nothing to refuse)', () => {
    const r = buildSubjectSeries(cols2025, outputsOf([{ occupancy: 0.716, adr: 288 }]), null, STR);
    expect(r.series.adr[5]).toBeNull();
    expect(r.boundary.comparable).toBe(true);
  });
});

describe('computePenetration (FON-95)', () => {
  const subject = emptySeries(9);
  const comp = emptySeries(9);
  const market = emptySeries(9);
  // 2024 anchor: subject 64% / $250 / $160 vs comp 69.38% / $305.73 / $212.14; market $231.
  subject.occupancy[5] = 0.64; subject.adr[5] = 250; subject.revpar[5] = 160;
  comp.occupancy[5] = 0.716 / 1.032; comp.adr[5] = 288 / 0.942; comp.revpar[5] = 206.2 / 0.972;
  market.occupancy[5] = 0.7; market.adr[5] = 231; market.revpar[5] = 161.7;
  // 2025 forecast: subject only (comp has no forecast source), market from CBRE.
  subject.occupancy[6] = 0.716; subject.adr[6] = 288; subject.revpar[6] = 206.2;
  market.occupancy[6] = 0.72; market.adr[6] = 300; market.revpar[6] = 216;

  const base = {
    cols: cols2025, subject, comp, market,
    indices: { mpi: 103.2, ari: 94.2, rgi: 97.2 },
    subjectKeys: 132, compKeys: 61, targets: null,
  };
  const row = (rows: ReturnType<typeof computePenetration>, key: string) => rows.find((r) => r.key === key)!;

  it('fair share of supply = subject ÷ (comp + subject), constant across columns, with the inputs in the trace', () => {
    const rows = computePenetration(base);
    const fs = row(rows, 'fair-share');
    expect(fs.cells[0].value).toBeCloseTo(132 / 193, 9);
    expect(fs.cells[0].text).toBe('68.39%');
    expect(fs.cells[0].trace).toBe('subject rooms 132 ÷ (comp-set rooms 61 + subject rooms 132) = 132 ÷ 193');
    expect(fs.cells[8].text).toBe('68.39%');
  });

  it('fair-share occupancy, actual share of demand and fair-share rooms revenue — only where both sides are reported', () => {
    const rows = computePenetration(base);
    expect(row(rows, 'fair-share-occ').cells[5].value).toBeCloseTo((132 * 0.64 + 61 * (0.716 / 1.032)) / 193, 9);
    expect(row(rows, 'actual-share').cells[5].value).toBeCloseTo((132 * 0.64) / (132 * 0.64 + 61 * (0.716 / 1.032)), 9);
    const blended = (132 * 160 + 61 * (206.2 / 0.972)) / 193;
    expect(row(rows, 'fair-share-rev').cells[5].value).toBeCloseTo(132 * 366 * blended, 3);
    expect(row(rows, 'fair-share-rev').cells[5].trace).toMatch(/132 × 366 days × blended RevPAR/);
    // 2025: no comp set → "—".
    expect(row(rows, 'fair-share-occ').cells[6].text).toBe('—');
    expect(row(rows, 'actual-share').cells[6].text).toBe('—');
  });

  it('variances: occupancy in points, ADR in $ and %, RevPAR in $ — signed', () => {
    const rows = computePenetration(base);
    expect(row(rows, 'occ-var').cells[5].value).toBeCloseTo((0.64 - 0.716 / 1.032) * 100, 9);
    expect(row(rows, 'occ-var').cells[5].text).toBe('−5.4 pts');
    expect(row(rows, 'adr-var').cells[5].text).toBe('−$56');
    expect(row(rows, 'adr-var-pct').cells[5].value).toBeCloseTo(250 / (288 / 0.942) - 1, 9);
    expect(row(rows, 'adr-var-pct').cells[5].text).toBe('−18.2%');
    expect(row(rows, 'revpar-var').cells[5].text).toBe('−$52');
  });

  it('revenue opportunity at par is signed; at target uses the MPI / ARI targets', () => {
    const rows = computePenetration({ ...base, targets: { mpi: 103.2, ari: 105 } });
    const par = row(rows, 'oppty-par').cells[5];
    expect(par.value).toBeCloseTo((206.2 / 0.972 - 160) * 132 * 366, 3);
    expect(par.text).toMatch(/^\$2,5\d\d,\d{3}$/);
    const target = row(rows, 'oppty-target').cells[5];
    const targetRevpar = (0.716 / 1.032) * 1.032 * (288 / 0.942) * 1.05;
    expect(target.value).toBeCloseTo((targetRevpar - 160) * 132 * 366, 3);
    expect(target.trace).toMatch(/MPI target 103\.2/);
    expect(target.trace).toMatch(/ARI target 105\.0/);

    // A subject above par: negative, printed with the sign — not hidden.
    const above = emptySeries(9);
    above.occupancy[5] = 0.8; above.adr[5] = 400; above.revpar[5] = 320;
    const neg = row(computePenetration({ ...base, subject: above }), 'oppty-par').cells[5];
    expect(neg.value).toBeLessThan(0);
    expect(neg.text).toMatch(/^−\$/);
  });

  it('with no target the at-target row is "—" everywhere and carries the reason', () => {
    const rows = computePenetration(base);
    const t = row(rows, 'oppty-target');
    expect(t.cells.every((c) => c.text === '—')).toBe(true);
    expect(t.reason).toMatch(/No MPI \/ ARI penetration target set/);
  });

  it('FON-95 pt 2 — forecast index cells show the per-year target where set, hold the STR index elsewhere, derive RGI', () => {
    const all105 = { value: 105, source: 'scalar' as const };
    const rows = computePenetration({
      ...base,
      targets: null,
      targetsByYear: { mpi: [null, { value: 115, source: 'by_year' }, null], ari: [all105, all105, all105] },
    });
    const mpi = row(rows, 'mpi');
    // Year 1 (2025): no MPI target → the published index held flat, as before.
    expect(mpi.cells[6].text).toBe('103.2');
    expect(mpi.cells[6].trace).toMatch(/held flat/);
    // Year 2 (2026): the by-year target, named as such.
    expect(mpi.cells[7].text).toBe('115.0');
    expect(mpi.cells[7].trace).toMatch(/MPI target 115\.0 \(set for Year 2\)/);
    expect(mpi.cells[7].trace).toMatch(/drives Year 2 occupancy/);
    // Historical columns never read a target.
    expect(mpi.cells[5].text).toBe('103.2');
    expect(mpi.cells[4].text).toBe('—');
    const ari = row(rows, 'ari');
    expect(ari.cells[6].text).toBe('105.0');
    expect(ari.cells[6].trace).toMatch(/all-years target/);
    // RGI is derived from the two targets — never an input; held flat where only one exists.
    const rgi = row(rows, 'rgi');
    expect(rgi.cells[7].value).toBeCloseTo((115 * 105) / 100, 9);
    expect(rgi.cells[7].text).toBe('120.8');
    expect(rgi.cells[7].trace).toMatch(/RGI derived = MPI target 115\.0 \(set for Year 2\) × ARI target 105\.0 \(all-years target\) ÷ 100/);
    expect(rgi.cells[6].text).toBe('97.2');
    expect(rgi.cells[6].trace).toMatch(/held flat/);
  });

  it('FON-95 pt 2 — revenue opportunity at target is priced per year against that year’s target', () => {
    const comp2 = emptySeries(9);
    comp2.occupancy[5] = comp.occupancy[5]; comp2.adr[5] = comp.adr[5]; comp2.revpar[5] = comp.revpar[5];
    comp2.occupancy[7] = 0.7; comp2.adr[7] = 310; comp2.revpar[7] = 217;
    const subj2 = emptySeries(9);
    subj2.occupancy[5] = 0.64; subj2.adr[5] = 250; subj2.revpar[5] = 160;
    subj2.occupancy[7] = 0.75; subj2.adr[7] = 280; subj2.revpar[7] = 210;
    const rows = computePenetration({
      ...base,
      subject: subj2,
      comp: comp2,
      targets: { mpi: 103.2, ari: 105 },
      targetsByYear: {
        mpi: [null, { value: 115, source: 'by_year' }, null],
        ari: [null, { value: 100, source: 'by_year' }, null],
      },
    });
    const t = row(rows, 'oppty-target');
    // Year 2: by-year MPI 115 / ARI 100 on the forecast 365-day year.
    const targetRevpar = 0.7 * 1.15 * 310 * 1.0;
    expect(t.cells[7].value).toBeCloseTo((targetRevpar - 210) * 132 * 365, 3);
    expect(t.cells[7].trace).toMatch(/MPI target 115\.0, set for this year/);
    expect(t.cells[7].trace).toMatch(/ARI target 100\.0, set for this year/);
    // The historical anchor still prices at the all-years figures.
    expect(t.cells[5].trace).toMatch(/MPI target 103\.2, all-years/);
    expect(t.reason).toBeNull();
    // Without any target at all the reason names both routes.
    expect(row(computePenetration({ ...base, targets: null, targetsByYear: { mpi: [null], ari: [null] } }), 'oppty-target').reason)
      .toMatch(/all years, or by year/);
  });

  it('FON-95 pt 2 — targetForColumn: by-year for a forecast column, else the all-years scalar', () => {
    const hist = cols2025.columns[5];
    const y2 = cols2025.columns[7];
    const byYear = { mpi: [null, { value: 115, source: 'by_year' as const }, null], ari: [null, null, null] };
    expect(targetForColumn(y2, 'mpi', { mpi: 103.2, ari: null }, byYear)).toEqual({ value: 115, source: 'by_year' });
    expect(targetForColumn(y2, 'ari', { mpi: 103.2, ari: 105 }, byYear)).toEqual({ value: 105, source: 'scalar' });
    expect(targetForColumn(hist, 'mpi', { mpi: 103.2, ari: null }, byYear)).toEqual({ value: 103.2, source: 'scalar' });
    expect(targetForColumn(y2, 'ari', null, byYear)).toBeNull();
    // The worker's per-year effective scalar keeps its "all-years" label.
    const scalarYear = { mpi: [null, { value: 110, source: 'scalar' as const }], ari: [null, null] };
    expect(targetForColumn(y2, 'mpi', null, scalarYear)).toEqual({ value: 110, source: 'scalar' });
  });

  it('indices vs the comp set are the STR-published values held flat where the subject is projected; vs market computed', () => {
    const rows = computePenetration(base);
    const mpi = row(rows, 'mpi');
    expect(mpi.cells[4].text).toBe('—'); // no prior-year comp set
    expect(mpi.cells[5].text).toBe('103.2');
    expect(mpi.cells[6].text).toBe('103.2');
    expect(mpi.cells[6].trace).toMatch(/held flat/);
    expect(mpi.cells[8].text).toBe('—'); // no subject projection in that column
    const vsMarket = row(rows, 'ari-market');
    expect(vsMarket.cells[5].value).toBeCloseTo((250 / 231) * 100, 9);
    expect(vsMarket.cells[6].value).toBeCloseTo((288 / 300) * 100, 9);
    expect(vsMarket.cells[7].text).toBe('—');
  });

  it('unknown room counts: every share row is "—" with the reason, never a zero', () => {
    const rows = computePenetration({ ...base, compKeys: null });
    for (const key of ['fair-share', 'fair-share-occ', 'actual-share', 'fair-share-rev']) {
      const r = row(rows, key);
      expect(r.cells.every((c) => c.text === '—')).toBe(true);
      expect(r.reason).toMatch(/Comp-set room count unknown/);
    }
  });
});

describe('compSetKeys — active roster keys only', () => {
  it('excludes a hotel the worker flags closed', () => {
    expect(
      compSetKeys({
        compset: [
          { name: 'The Betsy', keys: 130, status: 'active' },
          { name: 'Blue Moon Hotel', keys: 75, status: 'closed' },
          { name: 'The Tony', keys: 214 },
        ],
        total_keys: 419,
      }),
    ).toBe(344);
  });
  it('falls back to the rollup only when the roster yields nothing', () => {
    expect(compSetKeys({ compset: [], total_keys: 419 })).toBe(419);
    expect(compSetKeys({ compset: [{ name: 'X', keys: 0 }], total_keys: null })).toBeNull();
    expect(compSetKeys(null)).toBeNull();
  });
});

describe('comp-set forecast band (FON-60, Sam 2026-11-11)', () => {
  const fig = (value: number | null, basis?: 'actual' | 'forecast' | 'assumption', label?: string) => ({
    value, source: value == null ? null : ('computed' as const), inputs: [], detail: label ?? null, basis: basis ?? null, basis_label: label ?? null,
  });
  const y1 = { year: 1, deal_year: null, occupancy: fig(0.694, 'actual', 'Actual · STR TTM May 2025'), adr: fig(305.7, 'actual', 'Actual · STR TTM May 2025') };

  it('every grown year a market forecast → "grown at market forecast"', () => {
    const r = buildCompSeries(cols2025, STR, [
      y1,
      { year: 2, deal_year: null, occupancy: fig(0.70, 'forecast', 'Forecast · CoStar 2026'), adr: fig(315, 'forecast', 'Forecast · CoStar 2026') },
      { year: 3, deal_year: null, occupancy: fig(0.71, 'forecast', 'Forecast · CoStar 2027'), adr: fig(325, 'forecast', 'Forecast · CoStar 2027') },
    ]);
    expect(r.forecastFilled).toBe(true);
    expect(r.forecastBasisMix).toBe('forecast');
    expect(r.forecastBand).toBe(COMP_FORECAST_MARKET_LABEL);
    expect(r.forecastBand).toBe('comp set grown at market forecast');
  });

  it('forecast years then an assumption → "grown at market forecast, then assumption"', () => {
    const r = buildCompSeries(cols2025, STR, [
      y1,
      { year: 2, deal_year: null, occupancy: fig(0.70, 'forecast', 'Forecast · CoStar 2026'), adr: fig(315, 'forecast', 'Forecast · CoStar 2026') },
      { year: 3, deal_year: null, occupancy: fig(0.70, 'assumption', 'Assumption · carried forward'), adr: fig(325, 'assumption', 'Assumption · carried forward') },
    ]);
    expect(r.forecastBasisMix).toBe('mixed');
    expect(r.forecastBand).toBe(COMP_FORECAST_MIXED_LABEL);
    expect(r.forecastBand).toBe('comp set grown at market forecast, then assumption');
  });

  it('no forecast year (assumption chips, or an older worker with no basis) → "grown at market growth (assumption)"', () => {
    const chips = buildCompSeries(cols2025, STR, [
      y1,
      { year: 2, deal_year: null, occupancy: fig(0.70, 'assumption', 'Assumption · grown at market growth'), adr: fig(315, 'assumption', 'Assumption · grown at market growth') },
      { year: 3, deal_year: null, occupancy: fig(0.71, 'assumption', 'Assumption · grown at market growth'), adr: fig(325, 'assumption', 'Assumption · grown at market growth') },
    ]);
    expect(chips.forecastBasisMix).toBe('assumption');
    expect(chips.forecastBand).toBe(COMP_FORECAST_GROWN_LABEL);
    expect(chips.forecastBand).toBe('comp set grown at market growth (assumption)');
    // An older worker sends no basis: the ordinal says Year 2+ is grown → assumption.
    const older = buildCompSeries(cols2025, STR, [
      { year: 1, deal_year: null, occupancy: fig(0.694), adr: fig(305.7) },
      { year: 2, deal_year: null, occupancy: fig(0.70), adr: fig(315) },
    ]);
    expect(older.forecastBasisMix).toBe('assumption');
    expect(older.forecastBand).toBe(COMP_FORECAST_GROWN_LABEL);
  });

  it('nothing filled → no band (the section says "no comp-set forecast source")', () => {
    const r = buildCompSeries(cols2025, STR);
    expect(r.forecastFilled).toBe(false);
    expect(r.forecastBasisMix).toBeNull();
    expect(r.forecastBand).toBeNull();
  });

  // FON-60 (Sam 2026-11-16) — the Source chip said FORECAST while its subtext
  // read "Grown (assumption)": the subtext was keyed off the year ordinal, not
  // the basis. Chip, subtext and hover now read the ONE per-year basis.
  it('the Source subtext and hover follow the per-year basis the chip renders', () => {
    const r = buildCompSeries(cols2025, STR, [
      { year: 1, deal_year: null, occupancy: fig(0.69, 'forecast', 'Forecast · STR TTM, grown to Year 1 — 2026 occupancy: -1.2% (CoStar forecast); 2026 ADR: +1.8% (CoStar forecast)'), adr: fig(310, 'forecast', 'Forecast · …') },
      { year: 2, deal_year: null, occupancy: fig(0.70, 'forecast', 'Forecast · CoStar 2027'), adr: fig(315, 'forecast', 'Forecast · CoStar 2027') },
      { year: 3, deal_year: null, occupancy: fig(0.70, 'assumption', 'Assumption · carried forward'), adr: fig(325, 'assumption', 'Assumption · carried forward') },
    ]);
    const f = cols2025.firstForecastIndex;
    for (const [offset, basis, label, detail] of [
      [0, 'forecast', 'Grown (forecast)', 'grown at the market forecast'],
      [1, 'forecast', 'Grown (forecast)', 'grown at the market forecast'],
      [2, 'assumption', 'Grown (assumption)', 'grown at the market growth assumption'],
    ] as const) {
      const s = r.sources[f + offset];
      expect(s?.basis).toBe(basis);
      expect(s?.label).toBe(label);
      expect(s?.detail).toContain(detail);
      // Chip text and subtext agree: never FORECAST over "(assumption)".
      expect(s?.label.includes('assumption')).toBe(basis === 'assumption');
    }
    // Year 1 at the TTM level itself keeps its own subtext.
    expect(compGrownLabel('actual', 1)).toBe('STR TTM (Y1)');
    expect(compGrownLabel('forecast', 1)).toBe('Grown (forecast)');
    expect(compGrownLabel('assumption', 2)).toBe('Grown (assumption)');
  });
});

// QA round 5 (Sam, 2026-12-07, deal b67bfdee): the subtitle joined the first
// and last column LABELS — "2019–Oct 2029–Sep 2030" — because the last column
// is a deal-year span. The span is now the start year of the first column to
// the end year of the last, read off the column metadata (calendar year / deal
// year), with the label as the fallback.
describe('seriesSpanLabel — the subtitle year span', () => {
  const hist = (year: number): IaColumn => ({ key: `h${year}`, kind: 'historical', calendarYear: year, ordinal: null, label: String(year) });
  const fc = (ordinal: number, span: DealYearSpan | null, label: string, calendarYear: number | null = null): IaColumn => ({
    key: `f${ordinal}`, kind: 'forecast', calendarYear, dealYear: span, ordinal, label,
  });
  const octSpan = (ordinal: number, firstOct: number): DealYearSpan => ({
    year: ordinal, start: `${firstOct}-10-01`, end: `${firstOct + 1}-09-30`, label: `Oct ${firstOct}–Sep ${firstOct + 1}`, days: 365,
  });

  it('Kimpton: "2019", …, "Oct 2029–Sep 2030" → "2019–2030" (deal-year end, not the label)', () => {
    const columns = [hist(2019), hist(2020), hist(2021), hist(2022), hist(2023), hist(2024), fc(1, octSpan(1, 2025), 'Oct 2025–Sep 2026'), fc(5, octSpan(5, 2029), 'Oct 2029–Sep 2030')];
    expect(seriesSpanLabel(columns)).toBe('2019–2030');
  });

  it('calendar-year deal years read their own year; a Jan–Dec span ends in its single year', () => {
    const columns = [hist(2020), fc(1, { year: 1, start: '2026-01-01', end: '2026-12-31', label: 'Jan–Dec 2026', days: 365 }, '2026', 2026)];
    expect(seriesSpanLabel(columns)).toBe('2020–2026');
  });

  it('falls back to the label when a column carries no year metadata', () => {
    // No close date: the forecast columns are "Year n" with no calendar — the label stands.
    expect(seriesSpanLabel([hist(2019), fc(5, null, 'Year 5')])).toBe('2019–Year 5');
    // A label-only span (older column shape) still yields its end year.
    expect(seriesSpanLabel([{ key: 'h', kind: 'historical', calendarYear: null, ordinal: null, label: '2019' }, fc(5, null, 'Oct 2029–Sep 2030')])).toBe('2019–2030');
    // The TTM anchor column as the first column: the year its window STARTS in
    // (review nit 5 — "TTM May 2025" runs Jun 2024–May 2025, so 2024, not 2025).
    expect(seriesSpanLabel([{ key: 't', kind: 'historical', calendarYear: null, ordinal: null, label: 'TTM May 2025', ttmPeriodEnd: '2025-05' }, fc(1, octSpan(1, 2025), 'Oct 2025–Sep 2026')])).toBe('2024–2026');
    expect(ttmWindowStartYear('2025-05')).toBe(2024);
    expect(ttmWindowStartYear('2025-12')).toBe(2025); // Jan–Dec 2025
    expect(ttmWindowStartYear('2025-01')).toBe(2024); // Feb 2024–Jan 2025
    expect(ttmWindowStartYear(null)).toBeNull();
    // With historical calendar columns before it, the first column's own year still leads.
    expect(seriesSpanLabel([hist(2019), { key: 't', kind: 'historical', calendarYear: null, ordinal: null, label: 'TTM May 2025', ttmPeriodEnd: '2025-05' }, fc(1, octSpan(1, 2025), 'Oct 2025–Sep 2026')])).toBe('2019–2026');
  });

  it('one column, or none, prints that column alone / nothing', () => {
    expect(seriesSpanLabel([hist(2019)])).toBe('2019');
    expect(seriesSpanLabel([])).toBe('');
  });
});

// QA round 6 (Sam, 2026-12-11) — the Market tab's Index Summary link and sub-tab
// caption said "2019–2033" (hard-coded) while the Index Analysis subtitle said
// "2019–2030" (computed). One builder for the column inputs, one span over it.
describe('indexSeriesInputs / indexSeriesSpan — one span for every surface (QA round 6)', () => {
  const run = (years: number[]) => ({
    deal_id: 'd',
    engines: {
      revenue: {
        outputs: {
          years: years.map((_, i) => ({ year: i + 1, occupancy: 0.7, adr: 250 })),
          projection_deal_years: calDealYears(years),
        },
      },
    },
  }) as unknown as EngineOutputsResponse;

  it('the live shape (2025 close, six-year hold) spans 2019–2030, and equals the subtitle\u2019s own derivation', () => {
    const inputs = indexSeriesInputs(run([2025, 2026, 2027, 2028, 2029, 2030]), null, null);
    expect(inputs.forecastCount).toBe(6);
    expect(inputs.dealYears?.map((d) => d.label)[0]).toBe('Jan–Dec 2025');
    expect(indexSeriesSpan(inputs)).toBe('2019–2030');
    expect(indexSeriesSpan(inputs)).toBe(seriesSpanLabel(deriveIndexColumns(inputs).columns));
    expect(indexSeriesSpan(inputs)).not.toContain('2033');
  });

  it('the STR TTM period end and the subject document years ride in the same inputs', () => {
    const str: StrTrendAPI = { ttm_period_end: '2025-05-31', subject_annual: [{ calendar_year: 2022 } as never, { calendar_year: 2023 } as never] };
    const baseline = { years: [{ fiscal_year: 2021 }] } as unknown as HistoricalBaselineResponse;
    const inputs = indexSeriesInputs(null, baseline, str);
    expect(inputs.hasStrTtm).toBe(true);
    expect(inputs.strTtmPeriodEnd).toBe('2025-05-31');
    expect(inputs.documentYears).toEqual([2021, 2022, 2023]);
    // No run: the document years alone are the columns — 2021–2023, nothing guessed.
    expect(indexSeriesSpan(inputs)).toBe('2021–2023');
  });

  it('nothing loaded → no columns → null, so the caller omits the span rather than printing a placeholder', () => {
    const inputs = indexSeriesInputs(null, null, null);
    expect(inputs).toEqual({ dealYears: [], forecastCount: 0, documentYears: [], hasStrTtm: false, strTtmPeriodEnd: null });
    expect(indexSeriesSpan(inputs)).toBeNull();
  });
});
