/**
 * FON-61 (E-009 / E-007 / E-008) — Market tab reads the worker's single
 * comp-set derivation, prints the TTM blend's methodology from its inputs,
 * and fills Demand / Supply Growth from the MARKET_STUDY extraction.
 *
 * Contracts locked here:
 *
 *  1. ONE DERIVATION. The Inventory tile's hotel count and key count are the
 *     worker's `comp_set.active_count` / `active_keys` — 4 hotels / 344 keys
 *     when the STR roster lists 5 with one closed. The report's rollup
 *     (`comp_set_size` = 5) is never the headline.
 *
 *  2. CLOSED IS EXPLICIT AND VISIBLE. The roster lists the closed hotel with a
 *     "closed · excluded" chip and its reported keys struck through; the note
 *     names the marker (STR's "Closed - " label). With no marker, every hotel
 *     is counted and the note says so.
 *
 *  3. THE BLEND IS DEFINED FROM ITS INPUTS. The methodology line names the
 *     formula, the document, the period and the hotels — and is absent (not
 *     a generic claim) when the worker supplied no blend.
 *
 *  4. GROWTH TILES NEVER FABRICATE. A value renders with its period and
 *     document; a missing series renders the dash with the worker's reason
 *     ("not in the uploaded reports (no_source)").
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup, within } from '@testing-library/react';
import React from 'react';
import {
  CompSetRoster,
  SubmarketSnapshot,
  SupplyPipeline,
  PIPELINE_BUCKET_LABEL,
  pipelineBucketLabel,
  pipelineStatusTooltip,
  pipelineRoomsBasisNote,
  plainPipelineNote,
  ttmBlendMethodology,
  TTM_BLEND_READ_FAILED_NOTE,
  demandGrowthTile,
  supplyGrowthTile,
  monthLabel,
} from '@/components/project/MarketTab';
import type {
  MarketCompSetBlock,
  MarketTtmBlendBlock,
  MarketGrowthBlock,
  MarketSupplyGrowthBlock,
} from '@/lib/api';

afterEach(cleanup);

const STR_DOC = 'STR Trend - Anglers - Jun 2026.xlsx';
const MS_DOC = 'CoStar Submarket Report - South Beach.pdf';

// The tester's roster: 5 hotels listed, Blue Moon closed (STR label, 0 rooms)
// → 4 active hotels / 344 keys. `reported_comp_set_size` is the old "5 hotels".
const COMP_SET: MarketCompSetBlock = {
  hotels: [
    { index: 1, name: 'Z Ocean Hotel', name_as_reported: 'Z Ocean Hotel', keys: 40, status: 'active', status_source: null },
    { index: 2, name: 'Blue Moon Hotel', name_as_reported: 'Closed - Blue Moon Hotel', keys: 0, status: 'closed', status_source: 'str_closed_label' },
    { index: 3, name: 'The Betsy South Beach', name_as_reported: 'The Betsy South Beach', keys: 129, status: 'active', status_source: null },
    { index: 4, name: 'The Tony Hotel', name_as_reported: 'The Tony Hotel', keys: 68, status: 'active', status_source: null },
    { index: 5, name: 'Dream South Beach', name_as_reported: 'Dream South Beach', keys: 107, status: 'active', status_source: null },
  ],
  active_count: 4,
  active_keys: 344,
  closed_count: 1,
  closed_names: ['Blue Moon Hotel'],
  count_basis: 'active_roster',
  keys_basis: 'active_roster',
  status_available: true,
  reported_comp_set_size: 5,
  reported_total_keys: 344,
  source_doc_name: STR_DOC,
  source_doc_id: 'doc-str',
  source_page: 22,
  note: '1 closed hotel (Blue Moon Hotel) excluded from the count and the keys — marked closed by STR\'s "Closed - " roster label.',
};

const BLEND: MarketTtmBlendBlock = {
  occupancy_pct: 69.186,
  adr_usd: 295.1168,
  revpar_usd: 204.2181,
  subject_occupancy_pct: 71.4,
  subject_adr_usd: 278,
  subject_revpar_usd: 198.5,
  mpi: 1.032,
  ari: 0.942,
  rgi: 0.972,
  period_start: '2025-07',
  period_end: '2026-06',
  months: 12,
  period_basis: 'subject_monthly_series',
  report_year: 2026,
  inputs: [
    { field_name: 'ttm_performance.subject.occupancy_pct', value: 0.714, doc_name: STR_DOC, doc_id: 'doc-str', page: 3 },
    { field_name: 'ttm_performance.indices.mpi_occupancy_index', value: 103.2, doc_name: STR_DOC, doc_id: 'doc-str', page: 4 },
  ],
  documents: [STR_DOC],
  method: 'Comp-set Occupancy = subject TTM Occupancy ÷ MPI; …',
};

const DEMAND: MarketGrowthBlock = {
  value_pct: 4.2,
  period_label: 'TTM',
  basis: 'reported',
  inputs: [{ field_name: 'market_study.trend.ttm.demand_change_pct', value: 0.042, doc_name: MS_DOC, doc_id: 'doc-ms', page: 6 }],
  reason: null,
  detail: null,
};

const SUPPLY: MarketSupplyGrowthBlock = {
  existing_rooms: 12000,
  existing_period_label: null,
  under_construction_rooms: 600,
  final_planning_rooms: 300,
  planned_rooms: 1200,
  under_construction_pct: 5,
  final_planning_pct: 2.5,
  reported_supply_change_pct: 1.2,
  reported_supply_change_period: 'TTM',
  inputs: [
    { field_name: 'market_study.supply.existing_rooms', value: 12000, doc_name: MS_DOC, doc_id: 'doc-ms', page: 3 },
    { field_name: 'under_construction.total_rooms', value: 600, doc_name: MS_DOC, doc_id: 'doc-ms', page: 9 },
  ],
  reason: null,
  detail: null,
};

const NO_SOURCE: MarketGrowthBlock = {
  value_pct: null,
  period_label: null,
  basis: null,
  inputs: [],
  reason: 'no_source',
  detail: 'Demand growth (or a two-year demand series) is not in the uploaded reports.',
};

// Per-property perf rows from /market-data — anonymized by STR (all null).
const PERF = COMP_SET.hotels.map((h) => ({
  name: h.name_as_reported,
  keys: h.keys ?? null,
  occupancy_pct: null,
  adr_usd: null,
  revpar_usd: null,
}));

describe('CompSetRoster — closed hotels are marked and excluded (E-009)', () => {
  it('renders the closed row with a chip, struck keys, and the marker note', () => {
    render(<CompSetRoster hotels={COMP_SET.hotels} perf={PERF} note={COMP_SET.note} />);
    expect(screen.getAllByTestId('comp-set-hotel')).toHaveLength(4);
    const closed = screen.getByTestId('comp-set-hotel-closed');
    expect(within(closed).getByText('Blue Moon Hotel')).toBeInTheDocument();
    expect(within(closed).getByTestId('comp-set-closed-chip')).toHaveTextContent('closed · excluded');
    // The reported keys are shown struck through, never summed.
    expect(within(closed).getByTitle('Excluded from the comp-set keys').tagName).toBe('S');
    expect(screen.getByTestId('comp-set-note')).toHaveTextContent('Blue Moon Hotel');
    expect(screen.getByTestId('comp-set-note')).toHaveTextContent('"Closed - " roster label');
    // STR's label itself is not shown as the hotel's name.
    expect(screen.queryByText('Closed - Blue Moon Hotel')).not.toBeInTheDocument();
  });

  it('FON-126 — joins alias names on " · ", since a roster name can itself contain a comma', () => {
    const hotels = COMP_SET.hotels.map((h) =>
      h.index === 3 ? { ...h, merged_names: ['The Betsy Hotel', 'Betsy, The'] } : h,
    );
    render(<CompSetRoster hotels={hotels} perf={PERF} note={COMP_SET.note} />);
    expect(screen.getByTestId('comp-set-alias')).toHaveTextContent('also listed as The Betsy Hotel · Betsy, The');
    expect(screen.getByTestId('comp-set-alias')).not.toHaveTextContent('The Betsy Hotel, Betsy');
  });

  it('with no closed marker every hotel is a plain row and the note says so', () => {
    const hotels = COMP_SET.hotels.map((h) => ({ ...h, status: 'active' as const, status_source: null }));
    const note = 'No hotel in the roster carries a closed marker (status field or STR "Closed - " label), so every listed hotel is counted as active.';
    render(<CompSetRoster hotels={hotels} perf={PERF} note={note} />);
    expect(screen.getAllByTestId('comp-set-hotel')).toHaveLength(5);
    expect(screen.queryByTestId('comp-set-hotel-closed')).not.toBeInTheDocument();
    expect(screen.getByTestId('comp-set-note')).toHaveTextContent('every listed hotel is counted as active');
  });

  it('falls back to the /market-data rows (all active) on an older worker', () => {
    render(<CompSetRoster hotels={null} perf={PERF} note={null} />);
    expect(screen.getAllByTestId('comp-set-hotel')).toHaveLength(5);
    expect(screen.queryByTestId('comp-set-note')).not.toBeInTheDocument();
  });
});

describe('SubmarketSnapshot — one derivation feeds the count and the keys', () => {
  const derived = { occ: 69.186, adr: 295.1168, revpar: 204.2181 };

  it('shows 4 hotels / 344 keys with the closed exclusion, never the 5-hotel rollup', () => {
    render(
      <SubmarketSnapshot
        derivedComp={derived}
        compSet={COMP_SET}
        rosterCount={5}
        compKeyCount={344}
        blend={BLEND}
        demand={DEMAND}
        supply={SUPPLY}
        submarketLabel="Miami Beach"
      />,
    );
    const inventory = screen.getByText('Inventory').parentElement as HTMLElement;
    expect(within(inventory).getByText('4 hotels')).toBeInTheDocument();
    expect(within(inventory).getByText('344 keys in comp set · 1 closed excluded')).toBeInTheDocument();
    expect(screen.queryByText('5 hotels')).not.toBeInTheDocument();
  });

  it('prints the TTM blend methodology from the inputs: formula, document, period, hotels', () => {
    render(
      <SubmarketSnapshot
        derivedComp={derived}
        compSet={COMP_SET}
        rosterCount={5}
        compKeyCount={344}
        blend={BLEND}
        demand={null}
        supply={null}
        submarketLabel={null}
      />,
    );
    const line = screen.getByTestId('ttm-blend-methodology');
    expect(line).toHaveTextContent('Occupancy ÷ MPI, ADR ÷ ARI, RevPAR ÷ RGI');
    expect(line).toHaveTextContent(`Source: ${STR_DOC}`);
    expect(line).toHaveTextContent('Jul 2025 – Jun 2026 (12 months, subject monthly series)');
    // FON-126 — hotel names join on " · ": a name can itself contain a comma.
    expect(line).toHaveTextContent('4 active hotels: Z Ocean Hotel · The Betsy South Beach · The Tony Hotel · Dream South Beach; 344 keys; Blue Moon Hotel closed — excluded');
    expect(line).toHaveTextContent('Fondok applies no weighting of its own');
  });

  it('renders Demand / Supply Growth from the market study with period + document', () => {
    render(
      <SubmarketSnapshot
        derivedComp={derived}
        compSet={COMP_SET}
        rosterCount={5}
        compKeyCount={344}
        blend={BLEND}
        demand={DEMAND}
        supply={SUPPLY}
        submarketLabel={null}
      />,
    );
    const demand = screen.getByText('Demand Growth').parentElement as HTMLElement;
    expect(within(demand).getByText('+4.2%')).toBeInTheDocument();
    expect(within(demand).getByText(`TTM · ${MS_DOC}`)).toBeInTheDocument();
    const supply = screen.getByText('Under Construction').parentElement as HTMLElement;
    expect(within(supply).getByText('5.0%')).toBeInTheDocument();
    expect(within(supply).getByText('600 rooms under construction ÷ 12,000 existing · final planning 2.5%')).toBeInTheDocument();
  });

  it('a missing series is a dash with the worker reason, and no methodology line without a blend', () => {
    render(
      <SubmarketSnapshot
        derivedComp={derived}
        compSet={null}
        rosterCount={4}
        compKeyCount={344}
        blend={null}
        demand={NO_SOURCE}
        supply={{ ...SUPPLY, under_construction_rooms: null, under_construction_pct: null, final_planning_pct: null, inputs: [], reason: 'no_source', detail: 'under-construction rooms not in the uploaded reports.' }}
        submarketLabel={null}
      />,
    );
    const demand = screen.getByText('Demand Growth').parentElement as HTMLElement;
    expect(within(demand).getByText('—')).toBeInTheDocument();
    expect(within(demand).getByText('not in the uploaded reports (no_source)')).toBeInTheDocument();
    expect(within(demand).getByLabelText('No matching field')).toBeInTheDocument();
    const supply = screen.getByText('Under Construction').parentElement as HTMLElement;
    expect(within(supply).getByText('—')).toBeInTheDocument();
    // Older worker (no comp_set block): the fallback count is the roster rows
    // the keys are summed over — 4 — not a rollup.
    const inventory = screen.getByText('Inventory').parentElement as HTMLElement;
    expect(within(inventory).getByText('4 hotels')).toBeInTheDocument();
    expect(screen.queryByTestId('ttm-blend-methodology')).not.toBeInTheDocument();
  });
});

describe('SubmarketSnapshot — a failed blend READ is named, not passed off as "no TTM line" (review-12 nit B)', () => {
  const base = {
    derivedComp: null,
    compSet: null,
    rosterCount: 4,
    compKeyCount: 344,
    demand: NO_SOURCE,
    supply: SUPPLY,
    submarketLabel: null,
  } as const;

  it('ttm_blend_failed with no blend → the read-failed note where the methodology would be', () => {
    render(<SubmarketSnapshot {...base} blend={null} blendFailed />);
    expect(screen.queryByTestId('ttm-blend-methodology')).not.toBeInTheDocument();
    const note = screen.getByTestId('ttm-blend-read-failed');
    expect(note).toHaveTextContent(TTM_BLEND_READ_FAILED_NOTE);
    expect(TTM_BLEND_READ_FAILED_NOTE).toMatch(/could not be read/);
    expect(TTM_BLEND_READ_FAILED_NOTE).toMatch(/not a missing TTM line/);
  });

  it('no blend and no failure (the deal states no TTM line, or an older worker) → neither line', () => {
    render(<SubmarketSnapshot {...base} blend={null} />);
    expect(screen.queryByTestId('ttm-blend-methodology')).not.toBeInTheDocument();
    expect(screen.queryByTestId('ttm-blend-read-failed')).not.toBeInTheDocument();
  });

  it('a blend on the response wins over a stale flag — the methodology prints, never the note', () => {
    render(<SubmarketSnapshot {...base} compSet={COMP_SET} blend={BLEND} blendFailed />);
    expect(screen.getByTestId('ttm-blend-methodology')).toBeInTheDocument();
    expect(screen.queryByTestId('ttm-blend-read-failed')).not.toBeInTheDocument();
  });
});

describe('SupplyPipeline — submarket rows from the supply block', () => {
  it('lists inventory, under construction and final planning as rooms + share', () => {
    render(<SupplyPipeline compKeyCount={344} supply={SUPPLY} />);
    expect(screen.getByText('12,000 rooms')).toBeInTheDocument();
    expect(screen.getByText('600 rooms (5.0%)')).toBeInTheDocument();
    expect(screen.getByText('300 rooms (2.5%)')).toBeInTheDocument();
    expect(screen.getByText('1,200 rooms')).toBeInTheDocument();
    expect(screen.getByText('+1.2% · TTM')).toBeInTheDocument();
    expect(screen.getByText(`Pipeline shares = rooms ÷ existing submarket inventory. Source: ${MS_DOC}.`)).toBeInTheDocument();
  });

  it('without a market study every submarket row is a dash', () => {
    render(<SupplyPipeline compKeyCount={344} supply={null} />);
    expect(screen.getByText('344 keys')).toBeInTheDocument();
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(5);
    expect(screen.queryByText(/rooms \(/)).not.toBeInTheDocument();
  });
});

describe('pure helpers', () => {
  it('monthLabel', () => {
    expect(monthLabel('2025-07')).toBe('Jul 2025');
    expect(monthLabel('2026')).toBe('2026');
  });

  it('ttmBlendMethodology falls back to the report year and is null without a blend', () => {
    expect(ttmBlendMethodology(null, COMP_SET)).toBeNull();
    expect(ttmBlendMethodology({ ...BLEND, occupancy_pct: null, adr_usd: null, revpar_usd: null }, COMP_SET)).toBeNull();
    const line = ttmBlendMethodology({ ...BLEND, period_basis: 'report_year', period_start: null, period_end: null, months: null }, null);
    expect(line).toContain('trailing twelve months of the 2026 report');
    expect(line).toContain('comp set: the comp set as reported');
  });

  it('growth tiles: reported vs derived vs refused', () => {
    expect(demandGrowthTile({ ...DEMAND, basis: 'derived_from_series', period_label: '2024→2025' }).sub).toBe(
      `2024→2025 · ${MS_DOC} · derived from the demand series`,
    );
    expect(demandGrowthTile(null).sub).toBe('awaiting CoStar submarket report');
    expect(demandGrowthTile({ ...NO_SOURCE, reason: 'no_document' }).sub).toBe('awaiting CoStar submarket report (no_document)');
    expect(supplyGrowthTile({ ...SUPPLY, final_planning_pct: null }).sub).toBe('600 rooms under construction ÷ 12,000 existing');
    expect(supplyGrowthTile({ ...SUPPLY, under_construction_pct: -0.4 }).value).toBe('−0.4%');
  });

  it('a forecast rides the sub-line as forecast; a reported share says "as reported"', () => {
    // The live CoStar submarket report: latest annual actual + a 2026 forecast.
    const live = demandGrowthTile({ ...DEMAND, value_pct: 25, period_label: '2022', forecast_pct: 5, forecast_label: '2026 forecast' });
    expect(live.value).toBe('+25.0%');
    expect(live.sub).toBe(`2022 · ${MS_DOC} · 2026 forecast +5.0%`);
    // The report states "5.7% of inventory" but no inventory room count.
    const reported = supplyGrowthTile({
      ...SUPPLY,
      existing_rooms: null,
      under_construction_rooms: 1300,
      under_construction_pct: 5.7,
      under_construction_pct_basis: 'reported',
      final_planning_pct: null,
    });
    expect(reported.value).toBe('5.7%');
    expect(reported.sub).toBe('1,300 rooms under construction · 5.7% of inventory as reported');
    // Forecast only: the value stays a dash; the sub-line carries the forecast.
    const forecastOnly = demandGrowthTile({
      ...NO_SOURCE,
      forecast_pct: 5,
      forecast_label: '2026 forecast',
      forecast_input: { field_name: 'pnl_benchmark.market.demand_change_2026_forecast', value: 0.05, doc_name: MS_DOC, doc_id: 'doc-ms', page: 6 },
    });
    expect(forecastOnly.awaiting).toBe(true);
    expect(forecastOnly.sub).toBe(`no actual in the uploaded reports · 2026 forecast +5.0% · ${MS_DOC}`);
  });
});

describe('SupplyPipeline — live CoStar shape: reported share, forecast, filtered export list', () => {
  const LIVE_SUPPLY: MarketSupplyGrowthBlock = {
    existing_rooms: null,
    existing_period_label: null,
    under_construction_rooms: 1300,
    final_planning_rooms: 1300,
    planned_rooms: null,
    under_construction_pct: 5.7,
    final_planning_pct: null,
    under_construction_pct_basis: 'reported',
    final_planning_pct_basis: null,
    reported_supply_change_pct: 15,
    reported_supply_change_period: '2022',
    forecast_supply_change_pct: 5,
    forecast_supply_change_period: '2026 forecast',
    inputs: [
      { field_name: 'property_overview.rooms_under_construction_count', value: 1300, doc_name: 'Miami Beach-Hospitality-Submarket-2025-12-10', doc_id: 'doc-a', page: 3 },
    ],
    pipeline_hotels: [
      { name: 'Shore Club', keys: 100, status: 'Under Construction', bucket: 'under_construction', market: 'Miami, FL', submarket: 'Miami Beach', expected_open: null, doc_name: 'Miami Beach Supply 12.10.25.xlsx', doc_id: 'doc-b', page: 1 },
      { name: 'The Raleigh', keys: 60, status: 'Final Planning', bucket: 'final_planning', market: 'Miami, FL', submarket: 'Miami Beach', expected_open: '2027', doc_name: 'Miami Beach Supply 12.10.25.xlsx', doc_id: 'doc-b', page: 1 },
    ],
    pipeline_filter: { terms: ['miami beach'], matched: 2, total: 7, doc_name: 'Miami Beach Supply 12.10.25.xlsx', note: null },
    reason: null,
    detail: null,
  };

  it('renders the reported share, the forecast apart, and only the matched hotels', () => {
    render(<SupplyPipeline compKeyCount={344} supply={LIVE_SUPPLY} />);
    expect(screen.getByText('1,300 rooms (5.7%)')).toBeInTheDocument();
    expect(screen.getByText('+15.0% · 2022 · 2026 forecast +5.0%')).toBeInTheDocument();
    expect(screen.getByText(/Shares are the report’s own "% of inventory" figures/)).toBeInTheDocument();
    const list = screen.getByTestId('pipeline-hotels');
    expect(within(list).getAllByTestId('pipeline-hotel')).toHaveLength(2);
    expect(within(list).getByText('Shore Club')).toBeInTheDocument();
    // FON-126 — the stage from the bucket, the status as listed on hover.
    const raleighStage = within(list).getByText('Final planning');
    expect(raleighStage).toHaveAttribute('title', 'Status as listed: Final Planning');
    expect(screen.getByTestId('pipeline-filter')).toHaveTextContent(
      '2 of 7 rows in Miami Beach Supply 12.10.25.xlsx are in miami beach; the rest were not counted.',
    );
    expect(screen.queryByText('Seaport Hotel')).not.toBeInTheDocument();
  });

  it('says when no export row matched the deal market', () => {
    render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{
          ...LIVE_SUPPLY,
          pipeline_hotels: [],
          pipeline_filter: { terms: ['austin'], matched: 0, total: 7, doc_name: 'Miami Beach Supply 12.10.25.xlsx', note: 'no pipeline rows for Austin in Miami Beach Supply 12.10.25.xlsx' },
        }}
      />,
    );
    expect(screen.getByTestId('pipeline-filter')).toHaveTextContent('No pipeline rows for Austin in Miami Beach Supply 12.10.25.xlsx');
    expect(screen.queryAllByTestId('pipeline-hotel')).toHaveLength(0);
    expect(screen.queryByTestId('pipeline-listed')).not.toBeInTheDocument();
  });

  it('captions the list with the documents the listed projects come from, and claims no basis an older worker did not send', () => {
    render(<SupplyPipeline compKeyCount={344} supply={LIVE_SUPPLY} />);
    const caption = screen.getByTestId('pipeline-listed');
    expect(caption).toHaveTextContent('2 projects listed in Miami Beach Supply 12.10.25.xlsx.');
    expect(caption).not.toHaveTextContent('stated total');
    expect(caption).not.toHaveTextContent('sum of');
  });
});

// FON-126 (Sam QA 2026-11-23, deal b67bfdee) — the Pipeline Hotel table
// listed 9 Miami Beach projects from the CoStar submarket PDF while the
// note under it said the Supply workbook named no market for its 45 rows,
// so a reader could not tell whether the 9 fed the 1,326 / 1,300 totals.
describe('SupplyPipeline — FON-126: table caption and filter note agree on where the listed projects come from', () => {
  const PDF = 'Miami Beach-Hospitality-Submarket-2025-12-10.pdf';
  const XLSX = 'Miami Beach Supply 12.10.25.xlsx';
  const SAM_SUPPLY: MarketSupplyGrowthBlock = {
    existing_rooms: null,
    existing_period_label: null,
    under_construction_rooms: 1326,
    final_planning_rooms: 1300,
    planned_rooms: null,
    under_construction_pct: 5.7,
    final_planning_pct: null,
    under_construction_pct_basis: 'reported',
    final_planning_pct_basis: null,
    under_construction_rooms_basis: 'reported',
    final_planning_rooms_basis: 'reported',
    planned_rooms_basis: null,
    inputs: [{ field_name: 'property_overview.rooms_under_construction_total', value: 1326, doc_name: PDF, doc_id: 'doc-a', page: 15 }],
    pipeline_hotels: [
      { name: 'Grand Hyatt Miami Beach Convention Center', keys: 800, status: 'Under Construction', bucket: 'under_construction', doc_name: PDF, doc_id: 'doc-a', page: 15 },
      { name: 'Hilton Miami Beach', keys: 289, status: 'Under Construction', bucket: 'under_construction', doc_name: PDF, doc_id: 'doc-a', page: 15 },
      { name: 'Delano South Beach', keys: 170, status: 'Final Planning', bucket: 'final_planning', doc_name: PDF, doc_id: 'doc-a', page: 15 },
    ],
    pipeline_filter: {
      terms: ['miami beach, fl'],
      matched: 0,
      total: 45,
      doc_name: XLSX,
      market_unknown_rows: 45,
      listed_count: 3,
      listed_docs: [PDF],
      note: `${XLSX} names no market for any of its 45 pipeline rows; none was counted as Miami Beach, FL supply. The 3 projects listed are from ${PDF}, not from ${XLSX}.`,
    },
    reason: null,
    detail: null,
  };

  it('names the PDF above the table and says the totals are the report’s own, not a sum of the rows', () => {
    render(<SupplyPipeline compKeyCount={344} supply={SAM_SUPPLY} />);
    expect(screen.getByTestId('pipeline-listed')).toHaveTextContent(
      `3 projects listed in ${PDF}. Under construction and final planning are the report’s own stated totals, not a sum of the listed projects.`,
    );
    expect(within(screen.getByTestId('pipeline-hotels')).getAllByTestId('pipeline-hotel')).toHaveLength(3);
    expect(screen.getByTestId('pipeline-filter')).toHaveTextContent(
      `${XLSX} names no market for any of its 45 pipeline rows; none was counted as Miami Beach, FL supply. The 3 projects listed are from ${PDF}, not from ${XLSX}.`,
    );
  });

  it('says which total is a sum of the listed projects when the report states no total for it', () => {
    render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{ ...SAM_SUPPLY, final_planning_rooms: 170, final_planning_rooms_basis: 'summed' }}
      />,
    );
    expect(screen.getByTestId('pipeline-listed')).toHaveTextContent(
      'Under construction is the report’s own stated total, not a sum of the listed projects; final planning is the sum of the listed projects by status.',
    );
  });

  it('pipelineRoomsBasisNote claims nothing without a basis, and plainPipelineNote strips the diagnostics wherever they sit', () => {
    expect(pipelineRoomsBasisNote(null)).toBeNull();
    expect(pipelineRoomsBasisNote({ ...SAM_SUPPLY, under_construction_rooms_basis: undefined, final_planning_rooms_basis: undefined })).toBeNull();
    expect(pipelineRoomsBasisNote({ ...SAM_SUPPLY, final_planning_rooms: null })).toBe(
      'Under construction is the report’s own stated total, not a sum of the listed projects.',
    );
    expect(
      plainPipelineNote(
        `no pipeline rows for Austin in ${XLSX} (1 of 3 rows carry no market or submarket and were not counted). The 2 projects listed are from ${PDF}, not from ${XLSX}.`,
      ),
    ).toBe(`No pipeline rows for Austin in ${XLSX}. The 2 projects listed are from ${PDF}, not from ${XLSX}.`);
  });
});

/**
 * FON-126 (Sam QA 2026-11-27, deal b67bfdee) — the Pipeline Hotel table
 * showed raw status values ("under_construction", "planned") and its five
 * "planned" projects appeared to sit under a "Final planning 1,300" summary
 * row while "Planned / unentitled" showed nothing. The summary rows and the
 * table now share one set of stage names, the raw status is a tooltip, and a
 * stage the report gives no rooms for shows the dash — never "0 rooms".
 *
 * Shape pinned: 4 under construction + 5 planned projects, the report's own
 * totals 1,326 (under construction) / 1,300 (final planning). Project keys
 * other than Shore Club (100) and Aman (56) are synthetic test values.
 */
describe('FON-126 — Supply Pipeline stage labels (Sam 2026-11-27)', () => {
  const CO_STAR = 'Miami Beach-Hospitality-Submarket-2025-12-10';
  const project = (name: string, keys: number, status: 'under_construction' | 'planned') => ({
    name, keys, status, bucket: status, market: null, submarket: null, expected_open: null,
    doc_name: CO_STAR, doc_id: 'doc-a', page: 15,
  });
  const B67_SUPPLY: MarketSupplyGrowthBlock = {
    existing_rooms: null,
    existing_period_label: null,
    under_construction_rooms: 1326,
    under_construction_pct: 5.7,
    under_construction_pct_basis: 'reported',
    under_construction_rooms_basis: 'reported',
    final_planning_rooms: 1300,
    final_planning_pct: null,
    final_planning_pct_basis: null,
    final_planning_rooms_basis: 'reported',
    planned_rooms: 1035,
    planned_rooms_basis: 'summed',
    reported_supply_change_pct: null,
    reported_supply_change_period: null,
    forecast_supply_change_pct: null,
    forecast_supply_change_period: null,
    inputs: [{ field_name: 'ttm_performance.subject.rooms_under_construction', value: 1326, doc_name: CO_STAR, doc_id: 'doc-a', page: 4 }],
    pipeline_hotels: [
      project('Shore Club Miami Beach', 100, 'under_construction'),
      project('Aman Miami Beach', 56, 'under_construction'),
      project('Project C', 230, 'under_construction'),
      project('Project D', 940, 'under_construction'),
      project('Project E', 90, 'planned'),
      project('Project F', 150, 'planned'),
      project('Project G', 200, 'planned'),
      project('Project H', 275, 'planned'),
      project('Project I', 320, 'planned'),
    ],
    pipeline_filter: null,
    reason: null,
    detail: null,
  };

  it('the table shows the stage from the bucket — "Under construction" ×4, "Planned" ×5 — with the raw status as a tooltip', () => {
    render(<SupplyPipeline compKeyCount={344} supply={B67_SUPPLY} />);
    const list = screen.getByTestId('pipeline-hotels');
    const stages = within(list).getAllByTestId('pipeline-hotel-status');
    expect(stages.map((s) => s.textContent)).toEqual([
      'Under construction', 'Under construction', 'Under construction', 'Under construction',
      'Planned', 'Planned', 'Planned', 'Planned', 'Planned',
    ]);
    expect(stages[0]).toHaveAttribute('title', 'Status as listed: under_construction');
    expect(stages[4]).toHaveAttribute('title', 'Status as listed: planned');
    expect(within(list).queryByText('under_construction')).toBeNull();
    expect(within(list).queryByText('planned')).toBeNull();
  });

  // The summary row carrying `label` — the rows sit above the project list,
  // which now uses the SAME words (so a plain getByText is ambiguous by design).
  const summaryRow = (label: string): HTMLElement => {
    const span = screen
      .getAllByText(label, { selector: 'span' })
      .find((el) => !el.closest('[data-testid="pipeline-hotels"]'));
    if (!span) throw new Error(`no summary row "${label}"`);
    return span.closest('div') as HTMLElement;
  };

  it('the summary rows use the table’s own terms and the report’s totals: Under construction 1,326 · Final planning 1,300 · Planned 1,035', () => {
    render(<SupplyPipeline compKeyCount={344} supply={B67_SUPPLY} />);
    expect(summaryRow('Under construction')).toHaveTextContent('1,326 rooms (5.7%)');
    expect(summaryRow('Final planning')).toHaveTextContent('1,300 rooms');
    expect(summaryRow('Planned')).toHaveTextContent('1,035 rooms');
    expect(screen.queryByText('Planned / unentitled')).toBeNull();
    // The caption says which totals are the report's and which are summed.
    expect(screen.getByTestId('pipeline-listed')).toHaveTextContent(
      `9 projects listed in ${CO_STAR}. Under construction and final planning are the report’s own stated totals, not a sum of the listed projects; planned is the sum of the listed projects by status.`,
    );
  });

  it('a stage the report gives no rooms for shows the dash, never "0 rooms"', () => {
    render(<SupplyPipeline compKeyCount={344} supply={{ ...B67_SUPPLY, planned_rooms: null, planned_rooms_basis: null }} />);
    const planned = summaryRow('Planned');
    expect(planned).toHaveTextContent('—');
    expect(planned).not.toHaveTextContent('0 rooms');
  });

  it('pipelineBucketLabel / pipelineStatusTooltip: the bucket names the stage; with no bucket the status is shown as listed', () => {
    expect(pipelineBucketLabel('under_construction', 'under_construction')).toBe('Under construction');
    expect(pipelineBucketLabel('final_planning', 'Final Planning')).toBe('Final planning');
    expect(pipelineBucketLabel('planned', 'planned')).toBe('Planned');
    expect(pipelineBucketLabel(null, 'Abandoned')).toBe('Abandoned');
    expect(pipelineBucketLabel(null, null)).toBe('—');
    expect(pipelineStatusTooltip('planned', 'planned')).toBe('Status as listed: planned');
    expect(pipelineStatusTooltip('planned', 'Planned')).toBeUndefined();
    expect(pipelineStatusTooltip('under_construction', null)).toBeUndefined();
    expect(Object.values(PIPELINE_BUCKET_LABEL)).toEqual(['Under construction', 'Final planning', 'Planned']);
  });

  it('review pass 19: a row counted in no stage never shows an extractor enum as its stage', () => {
    // A renovation-noted "under_construction" cell is left out of every stage by the worker.
    expect(pipelineBucketLabel(null, 'under_construction')).toBe('Not counted');
    expect(pipelineBucketLabel(null, 'final_planning')).toBe('Not counted');
    expect(pipelineBucketLabel(null, 'planned')).toBe('Not counted');
    expect(pipelineStatusTooltip(null, 'under_construction')).toBe('Status as listed: under_construction');
    // Document wording is still shown as printed.
    expect(pipelineBucketLabel(null, 'Opening 2026')).toBe('Opening 2026');
    expect(pipelineBucketLabel(null, 'Under Construction (on hold)')).toBe('Under Construction (on hold)');
    expect(pipelineBucketLabel(null, 'Planned')).toBe('Planned');
  });

  it('review pass 20: the worker\'s renovation-noted flag reads "Not counted" whatever the printed status', () => {
    expect(pipelineBucketLabel(null, 'Under Construction', true)).toBe('Not counted');
    expect(pipelineBucketLabel(null, 'UNDER CONSTRUCTION', true)).toBe('Not counted');
    expect(pipelineBucketLabel(null, null, true)).toBe('Not counted');
    expect(pipelineStatusTooltip(null, 'Under Construction', true)).toBe(
      'Status as listed: Under Construction. A renovation is noted beside its stage, so it is counted in no stage.',
    );
    // A stage the worker counted keeps its label (the flag is only ever set on a no-stage row).
    expect(pipelineBucketLabel('under_construction', 'Under Construction', true)).toBe('Under construction');
    // Without the flag (an older worker), printed wording is shown as printed.
    expect(pipelineBucketLabel(null, 'Under Construction')).toBe('Under Construction');
  });
});
