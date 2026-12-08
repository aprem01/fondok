/**
 * Market → Supply Pipeline: the worker's detail reaches the screen (Sam QA
 * round 5, third review, important B — deal b67bfdee / run a9ff1b5d).
 *
 * The live shape names a source document (Under construction 1,326
 * `reported`) and carries NO reason, while Planned is listed-but-unsummable
 * (five projects without key counts; the report states 0). The worker says
 * so in `detail` — "Planned projects are listed without key counts (the
 * report states 0 rooms for the stage) — no room total can be summed for
 * them." — but the footer printed only the share note + Source, and the
 * Planned row was a bare "—" with nothing to open. Locked here: the detail
 * joins the footer whenever it is sent, beside the Source line; the
 * pipeline-filter note, which has its own line under the table, is not
 * repeated in it; the old footers are unchanged when there is no detail.
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import React from 'react';
import { SupplyPipeline } from '@/components/project/MarketTab';
import type { MarketSupplyGrowthBlock } from '@/lib/api';

afterEach(cleanup);

const DOC = 'Miami Beach-Hospitality-Submarket-2025-12-10';
const PLANNED_DETAIL =
  'Planned projects are listed without key counts (the report states 0 rooms for the stage) — no room total can be summed for them.';

const hotel = (n: number, keys: number | null, bucket: 'under_construction' | 'planned') => ({
  name: `Project ${n}`, keys, status: bucket, bucket, market: 'Miami, FL', submarket: 'Miami Beach',
  expected_open: null, doc_name: DOC, doc_id: 'doc-a', page: 15,
});

/** The live shape after the reader fixes: UC reported, Planned unsummable, no reason. */
const LIVE: MarketSupplyGrowthBlock = {
  existing_rooms: 23_100,
  existing_period_label: null,
  under_construction_rooms: 1326,
  final_planning_rooms: 1300,
  planned_rooms: null,
  under_construction_pct: 5.7,
  final_planning_pct: 5.6,
  under_construction_pct_basis: 'reported',
  final_planning_pct_basis: 'reported',
  under_construction_rooms_basis: 'reported',
  final_planning_rooms_basis: 'reported',
  planned_rooms_basis: null,
  reported_supply_change_pct: null,
  reported_supply_change_period: null,
  forecast_supply_change_pct: null,
  forecast_supply_change_period: null,
  inputs: [
    { field_name: 'ttm_performance.subject.rooms_under_construction', value: 1326, doc_name: DOC, doc_id: 'doc-a', page: 4 },
    { field_name: 'property_overview.planned_rooms', value: 0, doc_name: DOC, doc_id: 'doc-a', page: 3 },
  ],
  pipeline_hotels: [hotel(1, 147, 'under_construction'), hotel(5, null, 'planned'), hotel(6, null, 'planned')],
  pipeline_filter: null,
  reason: null,
  detail: PLANNED_DETAIL,
};

describe('SupplyPipeline — the worker detail is on the screen (review-3 important B)', () => {
  it('a sourced card with no reason still prints the unsummable-stage detail in its footer, beside the Source line', () => {
    render(<SupplyPipeline compKeyCount={344} supply={LIVE} />);
    const footer = screen.getByTestId('pipeline-footer');
    expect(footer).toHaveTextContent(PLANNED_DETAIL);
    expect(footer).toHaveTextContent(`Source: ${DOC}.`);
    expect(footer).toHaveTextContent(/^Shares are the report’s own "% of inventory" figures/);
  });

  it('the pipeline-filter note is not repeated in the footer — it has its own line under the table', () => {
    const note = '3 of 40 export rows are in Miami Beach; the rest were not counted.';
    render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{
          ...LIVE,
          detail: `${PLANNED_DETAIL} ${note}`,
          pipeline_filter: { terms: ['Miami Beach'], matched: 3, total: 40, doc_name: 'Pipeline.xlsx', note },
        }}
      />,
    );
    const footer = screen.getByTestId('pipeline-footer');
    expect(footer).toHaveTextContent(PLANNED_DETAIL);
    expect(footer).not.toHaveTextContent('3 of 40 export rows');
    expect(screen.getByTestId('pipeline-filter')).toHaveTextContent('3 of 40 export rows are in Miami Beach');
  });

  it('without a detail the footer is unchanged: share note + Source, or the default sentence', () => {
    const { unmount } = render(<SupplyPipeline compKeyCount={344} supply={{ ...LIVE, detail: null }} />);
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(
      `Shares are the report’s own "% of inventory" figures (no inventory room count is stated). Source: ${DOC}.`,
    );
    unmount();
    render(<SupplyPipeline compKeyCount={null} supply={null} />);
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(
      'Submarket inventory and pipeline populate from a CoStar submarket report (Market Study).',
    );
  });
});
