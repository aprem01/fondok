/**
 * Market → Supply Pipeline: the renovation footnote (QA round 6, Sam
 * 2026-12-11, deal b67bfdee / document 9f4630fa).
 *
 * The CoStar submarket PDF listed five "planned" hotels whose evidence was the
 * sentence "Other high-profile renovation projects include the 193-room Delano
 * South Beach …" — existing inventory closed for renovation. The worker now
 * keeps such projects out of every stage row and sends them apart as
 * `renovation_hotels` (+ `renovation_rooms_listed`). Locked here: the card
 * prints ONE footnote line from the API's own count and rooms when the list is
 * non-empty, and prints nothing (no dash, no node) when it is empty or absent
 * (an older worker). The stage rows are untouched: Planned stays the report's
 * stated 0, never 1,137.
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import React from 'react';
import { RENOVATION_SENTENCE_RE, SupplyPipeline, stripRenovationSentence } from '@/components/project/MarketTab';
import type { MarketSupplyGrowthBlock, MarketRenovationHotel } from '@/lib/api';

afterEach(() => {
  cleanup();
});

const DOC = 'Miami Beach-Hospitality-Submarket-2025-12-10.pdf';
const EXCLUSION =
  '5 listed renovation projects (1,137 rooms) are existing inventory and are not counted as new supply.';

const reno = (name: string, keys: number | null): MarketRenovationHotel => ({
  name, keys, status: 'planned', bucket: 'renovation', market: null, submarket: null,
  expected_open: null, doc_name: DOC, doc_id: 'doc-9f4630fa', page: 15,
});

const uc = (n: number, keys: number) => ({
  name: `UC ${n}`, keys, status: 'under_construction', bucket: 'under_construction' as const, market: null,
  submarket: null, expected_open: null, doc_name: DOC, doc_id: 'doc-9f4630fa', page: 19,
});

/** The live shape after the round-6 reader fix. */
const LIVE: MarketSupplyGrowthBlock = {
  existing_rooms: 23_162,
  existing_period_label: null,
  under_construction_rooms: 1326,
  final_planning_rooms: 1300,
  planned_rooms: 0,
  under_construction_pct: 5.7,
  final_planning_pct: 5.6,
  under_construction_pct_basis: 'computed',
  final_planning_pct_basis: 'computed',
  under_construction_rooms_basis: 'reported',
  final_planning_rooms_basis: 'reported',
  planned_rooms_basis: 'reported',
  reported_supply_change_pct: null,
  reported_supply_change_period: null,
  forecast_supply_change_pct: null,
  forecast_supply_change_period: null,
  inputs: [
    { field_name: 'under_construction.total_rooms', value: 1326, doc_name: DOC, doc_id: 'doc-9f4630fa', page: 3 },
    { field_name: 'market_study.supply.planned_rooms', value: 0, doc_name: DOC, doc_id: 'doc-9f4630fa', page: 3 },
  ],
  pipeline_hotels: [uc(1, 147), uc(2, 289), uc(3, 147), uc(4, 90)],
  pipeline_filter: null,
  reason: null,
  detail: EXCLUSION,
  renovation_hotels: [
    reno('Delano South Beach', 193), reno('SLS South Beach', 140), reno('Rosewood The Raleigh', 103),
    reno('Shore Club', 308), reno('Royal Palm', 393),
  ],
  renovation_rooms_listed: 1137,
  renovation_rooms_temporarily_closed: 2000,
};

describe('SupplyPipeline — renovation footnote (QA round 6)', () => {
  it('prints one footnote from the API count and rooms when renovation projects are listed', () => {
    render(<SupplyPipeline compKeyCount={344} supply={LIVE} />);
    const note = screen.getByTestId('pipeline-renovation-note');
    expect(note).toHaveTextContent('5 listed renovation projects (1,137 rooms) are existing inventory, not new supply');
    expect(screen.getAllByTestId('pipeline-renovation-note')).toHaveLength(1);
    // The fact is on the card once: the footer drops the worker's own sentence.
    expect(screen.getAllByText(/listed renovation project/)).toHaveLength(1);
    // The stage rows are the report's: Planned 0, never a "1,137 rooms" row value.
    expect(screen.getByText('0 rooms')).toBeInTheDocument();
    expect(screen.queryByText('1,137 rooms')).toBeNull();
    // The renovation hotels are not in the pipeline table.
    expect(screen.getAllByTestId('pipeline-hotel')).toHaveLength(4);
    expect(screen.queryByText('Delano South Beach')).toBeNull();
  });

  it('sums the listed keys itself when the worker sends the list without renovation_rooms_listed', () => {
    render(<SupplyPipeline compKeyCount={344} supply={{ ...LIVE, renovation_rooms_listed: null }} />);
    expect(screen.getByTestId('pipeline-renovation-note')).toHaveTextContent(
      '5 listed renovation projects (1,137 rooms) are existing inventory, not new supply',
    );
  });

  it('singular, and no room parenthetical when no listed project carries keys', () => {
    render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{ ...LIVE, renovation_hotels: [reno('Delano South Beach', null)], renovation_rooms_listed: null, detail: null }}
      />,
    );
    expect(screen.getByTestId('pipeline-renovation-note')).toHaveTextContent(
      /^1 listed renovation project is existing inventory, not new supply$/,
    );
  });

  it('omits the line entirely when the list is empty or absent (older worker)', () => {
    render(<SupplyPipeline compKeyCount={344} supply={{ ...LIVE, renovation_hotels: [], renovation_rooms_listed: null, detail: null }} />);
    expect(screen.queryByTestId('pipeline-renovation-note')).toBeNull();
    cleanup();
    const { renovation_hotels: _h, renovation_rooms_listed: _r, renovation_rooms_temporarily_closed: _c, ...older } = LIVE;
    render(<SupplyPipeline compKeyCount={344} supply={{ ...older, detail: null }} />);
    expect(screen.queryByTestId('pipeline-renovation-note')).toBeNull();
    expect(screen.queryByText(/renovation/)).toBeNull();
  });
});

// Review pass 4 (F24) — the live b67bfdee detail: the worker discloses the
// inferred siblings in a clause BEFORE the period. The footer used to keep the
// orphan "(4 read from the same sentence as a named renovation project)." and
// the footnote said nothing about it.
const LIVE_DETAIL_WITH_CLAUSE =
  '5 listed renovation projects (1,137 rooms) are existing inventory and are not counted as new supply ' +
  '(4 read from the same sentence as a named renovation project). Under construction: the report states 0 rooms.';
const LIVE_WITH_BASIS: MarketSupplyGrowthBlock = {
  ...LIVE,
  detail: LIVE_DETAIL_WITH_CLAUSE,
  renovation_hotels: [
    { ...reno('Delano South Beach', 193), basis: 'stated' },
    { ...reno('SLS South Beach', 140), basis: 'inferred' },
    { ...reno('Rosewood The Raleigh', 103), basis: 'inferred' },
    { ...reno('Shore Club', 308), basis: 'inferred' },
    { ...reno('Royal Palm', 393), basis: 'inferred' },
  ],
};

describe('SupplyPipeline — the inferred-sibling clause (review pass 4, F24)', () => {
  it('strips the whole worker sentence, clause included, from the footer — no orphan parenthetical', () => {
    render(<SupplyPipeline compKeyCount={344} supply={LIVE_WITH_BASIS} />);
    const footer = screen.getByTestId('pipeline-footer');
    expect(footer).not.toHaveTextContent('read from the same sentence');
    expect(footer).not.toHaveTextContent('(4');
    expect(footer).not.toHaveTextContent('existing inventory');
    expect(footer).toHaveTextContent('Under construction: the report states 0 rooms.');
  });

  it('carries the disclosure into the card footnote from the hotels\' own basis', () => {
    render(<SupplyPipeline compKeyCount={344} supply={LIVE_WITH_BASIS} />);
    expect(screen.getByTestId('pipeline-renovation-note')).toHaveTextContent(
      '5 listed renovation projects (1,137 rooms) are existing inventory, not new supply (4 read from the same sentence as a named renovation project)',
    );
  });

  it('says nothing about inference when every row is stated (or an older worker sends no basis)', () => {
    render(<SupplyPipeline compKeyCount={344} supply={LIVE} />);
    expect(screen.getByTestId('pipeline-renovation-note')).not.toHaveTextContent('read from the same sentence');
    cleanup();
    render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{ ...LIVE_WITH_BASIS, renovation_hotels: LIVE_WITH_BASIS.renovation_hotels!.map((h) => ({ ...h, basis: 'stated' })) }}
      />,
    );
    expect(screen.getByTestId('pipeline-renovation-note')).not.toHaveTextContent('read from the same sentence');
  });
});

describe('stripRenovationSentence (review pass 4, F24)', () => {
  it('removes the sentence with and without the inferred clause, leaving the rest of the detail intact', () => {
    expect(stripRenovationSentence(LIVE_DETAIL_WITH_CLAUSE)).toBe('Under construction: the report states 0 rooms.');
    expect(stripRenovationSentence(EXCLUSION + ' Under construction: the report states 0 rooms.')).toBe(
      'Under construction: the report states 0 rooms.',
    );
    expect(
      stripRenovationSentence(
        '1 listed renovation project (193 rooms) is existing inventory and is not counted as new supply (1 read from the same sentence as a named renovation project).',
      ),
    ).toBe('');
    expect(RENOVATION_SENTENCE_RE.test(LIVE_DETAIL_WITH_CLAUSE)).toBe(true);
    RENOVATION_SENTENCE_RE.lastIndex = 0;
  });
});
